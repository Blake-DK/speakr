"""What another site does with recordings through the studio's routes.

Another site can be the pages and this app the engine behind them: it works
with one API key of a service account that is a site administrator (STUDIO.md,
"What another site can do with a key"). Most of what it needs are routes the
studio and API v1 have anyway. This module holds the rest: uploads with an
idempotency key, a whole transcript in one request, the project a recording is
in, a merge, the progress of the jobs, and usage per month. Each one goes
through Speakr's own service for it, so queues, locks, shares, quotas and the
audit log stay the same.

Two rules of Speakr are answered here, for a recording of somebody else, by "an
administrator acts as the owner" (src/studio/admin_owner.py): its project and
a merge. Speakr keeps both for the recording's owner because they change the
owner's folders; a project's folder is the studio's, and who sees a project is
decided on its People list. For the same reason a key needs no share scope to
put a recording into a project (``into_project``), and still needs it for
everything else that shares: a tag, a person, a link.
"""

import json
from contextlib import contextmanager
from datetime import datetime

from flask import g, has_request_context, jsonify

from src.database import db
from src.studio import access, admin_owner, sharing
from src.studio.projects import ProjectError

IDEMPOTENCY_KEY_MAX = 100
MAX_ERROR = 300
MAX_USAGE_MONTHS = 36
MAX_TAGS = 20


# --- a project's folder and the share scope ---------------------------------

@contextmanager
def into_project(folder, merging=()):
    """While it holds, putting a recording into this project folder needs no share scope, and the
    recordings with these ids may be merged by the administrator who asked."""
    g._studio_project_folder = folder.id if folder is not None else None
    g._studio_merging = frozenset(merging)
    try:
        yield
    finally:
        g.pop('_studio_project_folder', None)
        g.pop('_studio_merging', None)


def decides_place(folder):
    """The marked lines in src/services/folder_assign.py (folder_share_refusal) and recording_merge.py."""
    return (has_request_context() and folder is not None
            and g.get('_studio_project_folder') == folder.id)


def merges(user_id, source, queued=False):
    """The marked lines in src/services/recording_merge.py: whether this account may merge somebody
    else's recording. When the merge is asked for, only the ones ``merge`` below has checked. When a
    queued merge runs, the worker checks its sources again: those of an administrator acting as the owner."""
    if not queued:
        return source.id in g.get('_studio_merging', ())
    from src.models import User
    return admin_owner.on_recording(db.session.get(User, user_id), source)


def project_folder_for_adding(project, role, user):
    """The folder a recording goes into; ProjectError when the user may not add one. Commits."""
    from src.services.folder_assign import folders_enabled
    if not access.capabilities(project, role, user)['add_recording']:
        raise ProjectError('studio.errors.membersOnly', 403)
    if not folders_enabled():
        raise ProjectError('studio.errors.foldersOff', 409)
    try:
        folder = sharing.ensure_folder(project)
        db.session.commit()
    except sharing.SharingError as exc:
        db.session.rollback()
        raise ProjectError(exc.key, exc.status, **exc.params)
    return folder


def projects_by_folder(user):
    """{folder id: project} of the projects the user may see."""
    return {p.folder_id: p for p in access.visible_projects(user) if access.project_folder(p) is not None}


def project_id_of(recording, user):
    project = projects_by_folder(user).get(recording.folder_id) if recording.folder_id else None
    return project.id if project is not None else None


# --- upload -----------------------------------------------------------------

def _refusal(key, status):
    from src.utils.localization import api_error
    return jsonify(api_error(key)), status


def upload(user, files, form, folder=None):
    """Speakr's own upload, into folder (None: none), with an optional Teams transcript. A Flask answer.

    Beside the fields of the upload page it takes API v1's ``participants`` and
    ``idempotency_key``. The same key again, from the same account, stores
    nothing and answers with the recording that is there, however long ago that
    was, for as long as the recording exists.
    """
    from src.api.recordings import ingest_uploaded_recording
    from src.models import Recording
    from src.services.recording_access import owned_condition
    from src.services.recording_ingestion import select_tags_and_folder
    from src.services.tag_apply import share_scope_refusal
    from src.studio import teams_upload
    from src.utils.dates import MeetingDateError, parse_meeting_date
    from src.utils.metadata_limits import PARTICIPANTS_MAX_CHARS
    from src.utils.speaker_labels import clean_participants

    segments = None
    if 'teams_transcript' in files or 'teams_transcript' in form:
        try:
            segments = teams_upload.read_segments(files.get('teams_transcript') or form.get('teams_transcript'))
        except teams_upload.TranscriptError:
            raise ProjectError('studio.errors.teamsTranscript')
    try:
        parse_meeting_date(form.get('meeting_date'))
    except MeetingDateError:
        return _refusal('invalid_meeting_date', 400)
    participants = (form.get('participants') or '').strip()
    if len(participants) > PARTICIPANTS_MAX_CHARS:
        return _refusal('participants_too_long', 400)
    key = (form.get('idempotency_key') or '').strip()
    if len(key) > IDEMPOTENCY_KEY_MAX:
        return _refusal('invalid_idempotency_key', 400)

    def replay():
        there = Recording.query.filter(owned_condition(user), Recording.upload_idempotency_key == key).first()
        if there is None:
            return None
        return jsonify({**there.to_dict(viewer_user=user), 'project_id': project_id_of(there, user),
                        'idempotent_replay': True}), 200

    if key and (answer := replay()) is not None:
        return answer

    form = form.copy()
    form.pop('folder_id', None)
    if folder is not None:
        form['folder_id'] = str(folder.id)
    # A tag can share too, and that is not the project's to decide.
    refusal = share_scope_refusal(select_tags_and_folder(form=form, owner=user).selected_tags, owner_id=user.id)
    if refusal is not None:
        return refusal

    def prepare(recording):
        if participants:
            recording.participants = clean_participants(participants) or None
        if key:
            recording.upload_idempotency_key = key
        if segments is not None:
            teams_upload.keep_with(segments)(recording)

    with into_project(folder):
        response = ingest_uploaded_recording(owner=user, uploaded_file=files.get('file'), form=form,
                                             prepare=prepare, on_conflict=replay if key else None)
    body, status = response if isinstance(response, tuple) else (response, response.status_code)
    data = body.get_json(silent=True) if status < 300 else None
    if not isinstance(data, dict) or not data.get('id') or 'project_id' in data:
        return response
    data['project_id'] = project_id_of(db.session.get(Recording, data['id']), user)
    return jsonify(data), status


# --- the transcript ---------------------------------------------------------

def replace_transcript(recording, user, segments, summarize):
    """Store these segments as the recording's transcript, as saving an edited transcript in Speakr does:
    the same checks, links to saved speakers, participants, search index and export. Commits.

    Returns (answer, status). The names stay as sent; none goes into anybody's
    list of saved speakers.
    """
    from src.api.recordings import _overlong_speaker_name, reindex_recording_chunks_async
    from src.file_exporter import export_recording
    from src.services import audit
    from src.services.reprocessing import follow_up_summary_after_edit, transcript_edit_error
    from src.services.speaker import participants_from_segments
    from src.services.speaker_links import link_list
    from src.studio import teams_upload
    from src.utils.localization import api_error
    from src.utils.speaker_labels import MAX_SPEAKER_NAME_LENGTH

    not_ready = transcript_edit_error(recording)
    if not_ready:
        return api_error(not_ready), 400
    try:
        lines = teams_upload.clean_segments(segments, times_required=False)
    except teams_upload.TranscriptError:
        raise ProjectError('studio.errors.transcript')
    if _overlong_speaker_name(lines, {}, recording):
        return api_error('speaker_name_too_long', max=MAX_SPEAKER_NAME_LENGTH), 400
    link_list(lines, recording)
    recording.transcription = json.dumps(lines, ensure_ascii=False)
    recording.participants = participants_from_segments(lines)
    audit.edited(recording, ['transcript'])
    db.session.commit()
    reindex_recording_chunks_async(recording.id)
    queued, deferred = follow_up_summary_after_edit(recording, user) if summarize else (False, None)
    if not queued:
        export_recording(recording.id)
    return {'success': True, 'recording_id': recording.id, 'segments': len(lines),
            'participants': recording.participants, 'summary_queued': queued, 'summary_deferred': deferred}, 200


# --- which project ----------------------------------------------------------

def move(recording, user, project, role):
    """Put the recording into the project's folder, or with project None into no folder. Commits.

    The recording's owner, and an administrator acting as the owner; anybody
    else as Speakr has it for a folder. Returns a refusal (a Flask answer), or None.
    """
    from src.services.folder_assign import assign_folder, folder_assign_error
    from src.services.recording_access import MOVE, can, is_owner
    from src.services.retention import DeleteScopeWatch

    acting = admin_owner.on_recording(user, recording)
    if not acting and not can(user, recording, MOVE):
        return _refusal('recording_modify_denied', 403)
    folder = None
    if project is not None:
        folder = project_folder_for_adding(project, role, user)
        if acting and not folder.group_id and not is_owner(recording, folder.user_id):
            # Only a shared project's folder shows its people a recording of somebody else.
            raise ProjectError('studio.errors.projectPrivate', 409)
    if not acting:
        error_key = folder_assign_error(recording, folder, user, 'folder_access_denied')
        if error_key:
            return _refusal(error_key, 403)
    watch = DeleteScopeWatch()
    watch.note(recording)
    assign_folder(recording, folder, by_owner=is_owner(recording, user))
    refusal = watch.refusal()
    if refusal is not None:
        db.session.rollback()
        return refusal
    db.session.commit()
    return None


def loose_recordings(user):
    """The recordings the user may open that are in no project they may see, newest first."""
    from src.models import Recording
    from src.services.recording_access import VIEW, allowed_ids, listed_condition
    from src.studio.projects import for_a_list
    folder_ids = list(projects_by_folder(user))
    query = Recording.query.options(*for_a_list()).filter(
        admin_owner.from_others(user, True, listed_condition(user.id, 'all')))
    if folder_ids:
        query = query.filter(db.or_(Recording.folder_id.is_(None), Recording.folder_id.notin_(folder_ids)))
    rows = query.order_by(Recording.created_at.desc(), Recording.id.desc()).all()
    viewable = allowed_ids(rows, user, VIEW)
    return [r for r in rows if r.id in viewable]


# --- merge ------------------------------------------------------------------

def merge(user, data, delete_originals):
    """Merge recordings into a new one, in the order given. A Flask answer.

    Speakr's own merge. Recordings of one person: done as that person, who may
    be somebody else for an administrator acting as the owner, and the new one
    is theirs. Recordings of several people: only an administrator, only when
    all are in one project; the new one belongs to the administrator's account,
    as an upload with its key does. Either way it goes into the first
    recording's project, and the people of the project see it.
    """
    from src.models import Recording, User
    from src.services.folder_assign import effective_folder
    from src.services.recording_access import VIEW, can, is_owner
    from src.services.recording_merge import (MAX_MERGE_SOURCES, MergeError, MergeScopeError,
                                              create_merge_recording, merge_quota_net_bytes)
    from src.services.storage_quota import StorageQuotaExceeded, check_room

    ids = data.get('recording_ids')
    if not isinstance(ids, list) or len(ids) < 2:
        return _refusal('merge_needs_two', 400)
    if len(ids) > MAX_MERGE_SOURCES:
        from src.utils.localization import api_error
        return jsonify(api_error('merge_too_many_sources', max=MAX_MERGE_SOURCES)), 400
    if any(isinstance(i, bool) or not isinstance(i, int) or not 0 < i < 2 ** 31 for i in ids):
        return _refusal('invalid_recording_ids', 400)
    title = data.get('title')
    if title is not None and (not isinstance(title, str) or len(title) > 200):
        raise ProjectError('studio.errors.fieldInvalid', field='title')
    rows = [db.session.get(Recording, i) for i in ids]
    if any(r is None or not can(user, r, VIEW) for r in rows):
        return _refusal('recording_not_found', 404)
    if not all(is_owner(r, user) or admin_owner.on_recording(user, r) for r in rows):
        return _refusal('recording_modify_denied', 403)
    folder = effective_folder(rows[0])
    in_project = folder is not None and folder.id in projects_by_folder(user)
    one_owner = len({r.user_id for r in rows}) == 1
    if not one_owner and not (in_project and {r.folder_id for r in rows} == {folder.id}):
        raise ProjectError('studio.errors.mergeOneProject', 409)
    owner = db.session.get(User, rows[0].user_id) if one_owner else user
    if owner is None:
        return _refusal('recording_not_found', 404)

    needed = merge_quota_net_bytes([r for r in rows if r.audio_deleted_at is None],
                                   delete_originals=delete_originals)
    try:
        if needed > 0:
            check_room(owner, int(needed))
        with into_project(folder if in_project else None, merging=() if one_owner else ids):
            merged = create_merge_recording(owner, ids, title=title, delete_originals=delete_originals)
    except StorageQuotaExceeded as exc:
        return exc.response()
    except MergeScopeError as exc:
        db.session.rollback()
        return exc.response
    except MergeError as exc:
        db.session.rollback()
        return jsonify({'error': str(exc), 'code': 'merge_refused'}), 400
    return jsonify({'success': True, 'recording_id': merged.id, 'status': merged.status,
                    'project_id': project_id_of(merged, user)}), 202


# --- tags -------------------------------------------------------------------

def set_tags(recording, user, words):
    """Make these words the recording's tags, no more and no fewer. A refusal (a Flask answer), or None. Commits.

    A word that is on the recording already stays the tag it is, whoever put it
    there; upper and lower case make no difference. Any other becomes a tag of
    this user's own. What is taken off is what the user sees and left out: for
    the account of another site that is every tag (admin_owner.display_tags),
    for anybody else Speakr's rule decides (tag_remove_error).
    """
    from sqlalchemy.exc import IntegrityError

    from src.api.tags import TAG_NAME_MAX_LENGTH
    from src.services.recording_access import is_owner
    from src.services.retention import DeleteScopeWatch
    from src.services.tag_apply import attach_tags, detach_tags, tag_remove_error

    if not isinstance(words, list) or len(words) > MAX_TAGS or not all(isinstance(w, str) for w in words):
        raise ProjectError('studio.errors.tags', max=MAX_TAGS, length=TAG_NAME_MAX_LENGTH)
    wanted = {}
    for word in (' '.join(w.split()) for w in words):
        if not word or len(word) > TAG_NAME_MAX_LENGTH:
            raise ProjectError('studio.errors.tags', max=MAX_TAGS, length=TAG_NAME_MAX_LENGTH)
        wanted.setdefault(word.casefold(), word)
    shown = recording.get_display_tags(user)
    left_out = [tag for tag in shown if tag.name.casefold() not in wanted]
    if not admin_owner.is_site_account(user):
        for tag in left_out:
            error_key = tag_remove_error(user, recording, tag)
            if error_key:
                return _refusal(error_key, 403)
    watch = DeleteScopeWatch()
    watch.note(recording)
    detach_tags(recording, left_out)
    there = {tag.name.casefold() for tag in shown}
    try:
        attach_tags(recording, _own_tags(user, [w for key, w in wanted.items() if key not in there]),
                    by_owner=is_owner(recording, user))
        refusal = watch.refusal()
        if refusal is not None:
            db.session.rollback()
            return refusal
        db.session.commit()
    except IntegrityError:
        # Another request made the same word at this moment; asked again, it is there.
        db.session.rollback()
        return _refusal('tag_name_exists', 409)
    db.session.refresh(recording)
    return None


def _own_tags(user, words):
    """This user's own tags with these names, the missing ones made. No commit."""
    from src.api.tags import _DEFAULT_TAG_COLOR
    from src.models import Tag
    own = {tag.name.casefold(): tag for tag in Tag.query.filter_by(user_id=user.id, group_id=None)} if words else {}
    tags = []
    for word in words:
        tag = own.get(word.casefold())
        if tag is None:
            tag = Tag(name=word, user_id=user.id, color=_DEFAULT_TAG_COLOR)
            db.session.add(tag)
        tags.append(tag)
    db.session.flush()
    return tags


# --- how long, whose voice, and nothing kept --------------------------------

def keep(recording, kept):
    """Whether automatic deletion leaves the recording alone. (answer, refusal). Commits."""
    from src.config import startup
    from src.services import audit
    from src.services.retention import DeleteScopeWatch, get_retention_days_for_recording
    watch = DeleteScopeWatch()
    watch.note(recording)
    recording.deletion_exempt = kept
    refusal = watch.refusal()
    if refusal is not None:
        db.session.rollback()
        return None, refusal
    audit.edited(recording, ['deletion_exempt'])
    db.session.commit()
    deletes = bool(startup.ENABLE_AUTO_DELETION)
    return {'success': True, 'recording_id': recording.id, 'keep': bool(recording.deletion_exempt),
            'auto_deletion': deletes,
            'retention_days': get_retention_days_for_recording(recording) if deletes else None}, None


def speaker_suggestions(recording, user):
    """{label: [{name, similarity}]}: saved voices like the ones in the recording, most alike first.

    The voices compared with are the recording's owner's, for the owner and for
    an administrator acting as the owner; anybody else gets their own, as in Speakr.
    """
    from src.services.voice_profiles import suggestions_for_recording
    whose = recording.user_id if admin_owner.on_recording(user, recording) else user.id
    return {label: [{'name': m['name'], 'similarity': m['similarity']} for m in matches[:3]]
            for label, matches in suggestions_for_recording(recording, whose).items()}


def summarize_unkept(user, part):
    """Title and summary of a Teams transcript of which nothing is stored: (answer, status). The view is an
    incognito route, so nothing of it is logged either."""
    from src.api import recordings as web
    from src.services import audit
    from src.services.budget import TokenBudgetExceeded
    from src.studio import teams_upload
    from src.tasks.processing import _generate_incognito_title, generate_incognito_summary
    from src.utils.localization import api_error
    if not web.ENABLE_INCOGNITO_MODE:
        audit.record('incognito.used', outcome='denied')
        return api_error('incognito_disabled'), 403
    try:
        transcription = teams_upload.read_segments(part)
    except teams_upload.TranscriptError:
        audit.record('incognito.used', outcome='failed')
        raise ProjectError('studio.errors.teamsTranscript')
    answer = {'incognito': True, 'transcription': transcription, 'summary': None}
    try:
        answer['summary'] = generate_incognito_summary(transcription, user)
    except TokenBudgetExceeded as exc:
        answer.update(summary_error=str(exc), summary_budget_exceeded=True)
    answer['title'] = _generate_incognito_title(transcription, user)
    audit.record('incognito.used', outcome='success')
    return answer, 200


def with_segments(answer):
    """The answer of an upload that keeps nothing, with its transcript as a list too."""
    try:
        lines = json.loads(answer.get('transcription') or '[]')
    except ValueError:
        lines = None
    answer['segments'] = lines if isinstance(lines, list) else None
    return answer


# --- progress ---------------------------------------------------------------

def short_error(recording):
    """Why the recording failed, in at most MAX_ERROR characters; None when it did not."""
    if recording.status != 'FAILED':
        return None
    return ' '.join((recording.error_message or '').split())[:MAX_ERROR] or None


def progress(recording):
    """What the recording waits for: its jobs, the one that runs or runs next first."""
    from src.services.job_queue import job_queue
    from src.utils.dates import utc_iso
    jobs = sorted(job_queue.get_active_jobs(recording.id), key=lambda j: (j.status != 'processing', j.id))
    return {
        'recording_id': recording.id,
        'status': recording.status,
        'error': short_error(recording),
        'audio_ready': bool(recording.audio_path) and recording.audio_deleted_at is None,
        'jobs': [{
            'id': job.id,
            'type': job.job_type,
            'status': job.status,
            'stage': job.job_stage(),
            'progress': job.progress(),
            'progress_kind': job.progress_kind_or_default(),
            'queue_position': job_queue.position_of_job(job),
            'cancel_requested': job.cancel_requested_at is not None,
            'can_cancel': job.can_cancel(),
            'created_at': utc_iso(job.created_at),
            'started_at': utc_iso(job.started_at),
        } for job in jobs],
    }


# --- usage ------------------------------------------------------------------

def usage_per_month(months):
    """The whole site's use, one entry per calendar month, the current one last.

    Speech-to-text minutes and the tokens of summaries and titles are Speakr's
    own counts; ``chats`` are the studio's answers, by provider, with the token
    counts the provider reported.
    """
    from src.services.token_tracking import token_tracker
    from src.services.transcription_tracking import transcription_tracker
    from src.studio.models import StudioMessage
    out = {}
    for row in token_tracker.get_monthly_stats(months):
        out[(row['year'], row['month'])] = {
            'month': f"{row['year']:04d}-{row['month']:02d}", 'tokens': row['tokens'], 'token_cost': row['cost'],
            'transcription_minutes': 0, 'transcription_cost': 0, 'chats': {}}
    for row in transcription_tracker.get_monthly_stats(months):
        entry = out.get((row['year'], row['month']))
        if entry is not None:
            entry.update(transcription_minutes=row['minutes'], transcription_cost=row['cost'])
    first = min(out)
    answers = db.session.query(StudioMessage.created_at, StudioMessage.provider, StudioMessage.usage).filter(
        StudioMessage.role == 'assistant', StudioMessage.created_at >= datetime(first[0], first[1], 1))
    for created_at, provider, counted in answers:
        entry = out.get((created_at.year, created_at.month))
        if entry is None:
            continue
        chats = entry['chats'].setdefault(provider or 'unknown', {'answers': 0})
        chats['answers'] += 1
        try:
            counts = json.loads(counted or '{}')
        except ValueError:
            counts = {}
        for name, value in (counts.items() if isinstance(counts, dict) else ()):
            if isinstance(value, int) and not isinstance(value, bool):
                chats[name] = chats.get(name, 0) + value
    return [out[key] for key in sorted(out)]
