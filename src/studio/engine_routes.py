"""Routes for another site that uses this app as its engine (src/studio/engine.py).

They answer to an API key with the scope each one names, and to a signed-in
browser like every studio route. STUDIO.md, "What another site can do with a
key", lists them with the other routes a key opens.
"""

from flask import jsonify, request
from flask_login import current_user, login_required

from src.database import db
from src.services import audit
from src.services.recording_access import (DELETE, EDIT, KEEPING, PERSONAL_TAG, REPROCESS, VIEW, authorized,
                                           scope_refusal)
from src.studio import access, engine, projects
from src.studio.routes import _error, _not_found, studio_bp
from src.utils.incognito_logging import incognito_route
from src.utils.token_auth import require_scope


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _refused(exc):
    db.session.rollback()
    return _error(exc.key, exc.status, **exc.params)


def _flag(data, name):
    """A true or false of the request; anything else is refused rather than guessed."""
    value = data.get(name, False)
    if not isinstance(value, bool):
        raise projects.ProjectError('studio.errors.fieldInvalid', field=name)
    return value


@studio_bp.route('/api/studio/recordings/loose', methods=['GET'])
@require_scope('read')
@login_required
def loose_recordings():
    """The recordings in no project the person may see."""
    return jsonify({'items': projects.recording_list(current_user, engine.loose_recordings(current_user))})


@studio_bp.route('/api/studio/recordings/loose', methods=['POST'])
@require_scope('upload')
@login_required
def upload_loose_recording():
    """An upload into no project: a meeting whose project nobody has chosen yet."""
    try:
        return engine.upload(current_user, request.files, request.form)
    except projects.ProjectError as exc:
        return _refused(exc)


@studio_bp.route('/api/studio/recordings/<int:recording_id>/transcript', methods=['PUT'])
@require_scope('write')
@login_required
@audit.emits('recording.edited')
def replace_recording_transcript(recording_id):
    """{"segments": [{speaker, sentence, start_time, end_time}], "summarize": false}"""
    data = _body()
    try:
        summarize = _flag(data, 'summarize')
        refusal = scope_refusal(REPROCESS, summarize)
        if refusal is not None:
            return refusal
        recording, error = authorized(recording_id, current_user, EDIT, 'recording_edit_denied')
        if error:
            return error
        answer, status = engine.replace_transcript(recording, current_user, data.get('segments'), summarize)
    except projects.ProjectError as exc:
        return _refused(exc)
    return jsonify(answer), status


@studio_bp.route('/api/studio/recordings/<int:recording_id>/project', methods=['PUT'])
@require_scope('write')
@login_required
def move_recording(recording_id):
    """{"project_id": 7}, or null for no project."""
    recording, error = authorized(recording_id, current_user, VIEW)
    if error:
        return error
    data = _body()
    wanted = data.get('project_id')
    if 'project_id' not in data or isinstance(wanted, bool) or not isinstance(wanted, (int, type(None))):
        return _error('studio.errors.fieldInvalid', 400, field='project_id')
    project = role = None
    if wanted is not None:
        project, role = access.project_for(wanted, current_user)
        if project is None:
            return _not_found()
    try:
        refusal = engine.move(recording, current_user, project, role)
    except projects.ProjectError as exc:
        return _refused(exc)
    if refusal is not None:
        return refusal
    return jsonify({'success': True, 'recording_id': recording.id,
                    'project_id': engine.project_id_of(recording, current_user)})


@studio_bp.route('/api/studio/recordings/<int:recording_id>/tags', methods=['PUT'])
@require_scope('write')
@login_required
def set_recording_tags(recording_id):
    """{"tags": ["budget", "night shoot"]}: the recording has exactly these afterwards."""
    recording, error = authorized(recording_id, current_user, PERSONAL_TAG)
    if error:
        return error
    try:
        refusal = engine.set_tags(recording, current_user, _body().get('tags'))
    except projects.ProjectError as exc:
        return _refused(exc)
    if refusal is not None:
        return refusal
    return jsonify({'success': True, 'recording_id': recording.id,
                    'tags': projects.tag_list(recording.get_display_tags(current_user))})


@studio_bp.route('/api/studio/recordings/<int:recording_id>/keep', methods=['PUT'])
@require_scope('write')
@login_required
@audit.emits('recording.edited')
def keep_recording(recording_id):
    """{"keep": true}: automatic deletion leaves the recording alone."""
    recording, error = authorized(recording_id, current_user, KEEPING)
    if error:
        return error
    data = _body()
    if not isinstance(data.get('keep'), bool):
        return _error('studio.errors.fieldInvalid', 400, field='keep')
    answer, refusal = engine.keep(recording, data['keep'])
    return refusal if refusal is not None else jsonify(answer)


@studio_bp.route('/api/studio/recordings/<int:recording_id>/translate', methods=['POST'])
@require_scope('process')
@login_required
@audit.emits('recording.reprocessed')
def translate_recording(recording_id):
    """{"target_language": "Danish"}: Speakr's own translation of the transcript."""
    from src.api.recordings import translate_transcription
    return translate_transcription(recording_id)


@studio_bp.route('/api/studio/recordings/<int:recording_id>/speaker-suggestions', methods=['GET'])
@require_scope('read')
@login_required
def recording_speaker_suggestions(recording_id):
    recording, error = authorized(recording_id, current_user, VIEW)
    if error:
        return error
    return jsonify(engine.speaker_suggestions(recording, current_user))


@studio_bp.route('/api/studio/recordings/unkept', methods=['POST'])
@require_scope('upload', 'process')
@login_required
@incognito_route
def upload_unkept():
    """Speakr's incognito upload, whose fields these are; or a Teams transcript alone. Nothing is stored."""
    from src.api.recordings import upload_incognito
    if 'teams_transcript' in request.files or 'teams_transcript' in request.form:
        try:
            answer, status = engine.summarize_unkept(
                current_user, request.files.get('teams_transcript') or request.form.get('teams_transcript'))
        except projects.ProjectError as exc:
            return _refused(exc)
        return jsonify(engine.with_segments(answer) if status == 200 else answer), status
    response = upload_incognito()
    if response.status_code != 200:
        return response
    return jsonify(engine.with_segments(response.get_json()))


@studio_bp.route('/api/studio/recordings/merge', methods=['POST'])
@require_scope('write')
@login_required
@audit.emits('recording.merged')
def merge_recordings():
    """{"recording_ids": [3, 4], "title": "...", "delete_originals": false}, in the order they are joined."""
    data = _body()
    try:
        delete_originals = _flag(data, 'delete_originals')
        refusal = scope_refusal(DELETE, delete_originals)
        if refusal is not None:
            return refusal
        return engine.merge(current_user, data, delete_originals)
    except projects.ProjectError as exc:
        return _refused(exc)


@studio_bp.route('/api/studio/recordings/<int:recording_id>/progress', methods=['GET'])
@require_scope('read')
@login_required
def recording_progress(recording_id):
    recording, error = authorized(recording_id, current_user, VIEW)
    if error:
        return error
    return jsonify(engine.progress(recording))


@studio_bp.route('/api/studio/jobs/<int:job_id>', methods=['DELETE'])
@require_scope('process')
@login_required
@audit.emits('recording.job.canceled', 'admin.job.canceled')
def cancel_job(job_id):
    """Cancel a waiting or running job. An ended one is left as it is: removing it can delete a recording."""
    from src.services import job_actions
    from src.utils.localization import api_error
    outcome = job_actions.cancel(job_id, current_user)
    if not outcome.ok:
        db.session.rollback()
        if outcome.status == 403:  # as every studio route: nothing says that it exists
            return jsonify(api_error('job_not_found')), 404
        return jsonify(api_error(outcome.error)), outcome.status
    canceled = outcome.result == 'removed'
    return jsonify({'success': True, 'canceled': canceled, 'cancel_requested': not canceled}), outcome.status


@studio_bp.route('/api/studio/usage', methods=['GET'])
@require_scope('read')
@login_required
def usage():
    """?months=12: the whole site's use per month, for administrators."""
    if not getattr(current_user, 'is_admin', False):
        return _error('studio.errors.adminOnly', 403)
    months = request.args.get('months', 12, type=int)
    return jsonify({'months': engine.usage_per_month(max(1, min(months, engine.MAX_USAGE_MONTHS)))})
