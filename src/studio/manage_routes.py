"""The routes of src/studio/manage.py. STUDIO.md, "Running the site with a key", lists them."""

from functools import wraps

from flask import jsonify, request
from flask_login import current_user, login_required

from src.database import db
from src.services import audit
from src.studio import manage
from src.studio.chat_routes import save_settings, tried
from src.studio.engine_routes import _body, _refused
from src.studio.projects import ProjectError
from src.studio.routes import _error, studio_bp
from src.utils.localization import api_error
from src.utils.token_auth import require_scope


def _administrators(view):
    @wraps(view)
    def guarded(**kwargs):
        if not getattr(current_user, 'is_admin', False):
            return _error('studio.errors.adminOnly', 403)
        try:
            return view(**kwargs)
        except ProjectError as exc:
            return _refused(exc)
    return guarded


@studio_bp.route('/api/studio/manage/models', methods=['GET'])
@require_scope('manage')
@login_required
@_administrators
def manage_models():
    return jsonify(manage.models())


@studio_bp.route('/api/studio/manage/models', methods=['PUT'])
@require_scope('manage')
@login_required
@_administrators
def manage_set_models():
    refusal = save_settings(manage.model_settings(_body()))
    return refusal or jsonify(manage.models())


@studio_bp.route('/api/studio/manage/models/test', methods=['POST'])
@require_scope('manage')
@login_required
@_administrators
def manage_test_model():
    data = _body()
    return tried(data.get('maker'), data.get('model'))


@studio_bp.route('/api/studio/manage/usage', methods=['GET'])
@require_scope('manage')
@login_required
@_administrators
def manage_usage():
    months = request.args.get('months', 12, type=int)
    return jsonify(manage.usage(max(1, min(months, manage.MAX_MONTHS))))


@studio_bp.route('/api/studio/manage/limits/<int:user_id>', methods=['PUT'])
@require_scope('manage')
@login_required
@_administrators
def manage_set_limits(user_id):
    limits = manage.set_limits(user_id, _body())
    return jsonify(limits) if limits else (jsonify(api_error('user_not_found')), 404)


@studio_bp.route('/api/studio/manage/jobs', methods=['GET'])
@require_scope('manage')
@login_required
@_administrators
def manage_jobs():
    return jsonify({'items': manage.jobs()})


def _job_answer(outcome):
    if not outcome.ok:
        db.session.rollback()
        return jsonify(api_error(outcome.error)), outcome.status
    return jsonify({'success': True}), outcome.status


@studio_bp.route('/api/studio/manage/jobs/<int:job_id>/retry', methods=['POST'])
@require_scope('manage')
@login_required
@_administrators
@audit.emits('admin.job.retried')
def manage_retry_job(job_id):
    from src.services import job_actions
    return _job_answer(job_actions.retry(job_id, current_user, admin=True))


@studio_bp.route('/api/studio/manage/jobs/<int:job_id>/cancel', methods=['POST'])
@require_scope('manage')
@login_required
@_administrators
@audit.emits('recording.job.canceled', 'admin.job.canceled')
def manage_cancel_job(job_id):
    from src.services import job_actions
    return _job_answer(job_actions.cancel(job_id, current_user, admin=True))


@studio_bp.route('/api/studio/manage/jobs/clear', methods=['POST'])
@require_scope('manage')
@login_required
@_administrators
@audit.emits('admin.jobs.cleared')
def manage_clear_jobs():
    """Takes the lines of ended jobs off the list. The recordings stay, those of failed uploads too."""
    from src.services import job_actions
    status = manage.CLEARABLE.get(str(_body().get('which')))
    if status is None:
        return jsonify(api_error('job_clear_status_invalid')), 400
    return jsonify({'success': True, 'count': job_actions.clear(current_user, status, admin=True)})


@studio_bp.route('/api/studio/manage/deletion', methods=['GET'])
@require_scope('manage')
@login_required
@_administrators
def manage_deletion():
    return jsonify(manage.deletion())


@studio_bp.route('/api/studio/manage/deletion', methods=['PUT'])
@require_scope('manage')
@login_required
@_administrators
def manage_set_deletion():
    return jsonify(manage.set_deletion(_body()))


@studio_bp.route('/api/studio/manage/log', methods=['GET'])
@require_scope('manage')
@login_required
@_administrators
@audit.emits('audit.viewed')
def manage_log():
    limit = request.args.get('limit', 100, type=int)
    return jsonify({'items': manage.log(max(1, min(limit, manage.MAX_LOG_LINES)),
                                        request.args.get('before', type=int))})
