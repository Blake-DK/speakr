"""Routes of the studio's chats and of its chat settings (administrators only).

Every route that names a chat or a project finds it through
``access.project_for``; a person who may not see the project gets 404 for
the project and for every chat and message in it. The rules are in
src/studio/chats.py, src/studio/attachments.py and src/studio/providers/.
"""

import re

from flask import abort, jsonify, request
from flask_login import current_user, login_required

from src.database import db
from src.services import audit
from src.utils.error_body import redact_secrets
from src.utils.token_auth import require_scope
from src.studio import access, attachments, chats, images, providers, workflows
from src.studio.i18n import studio_message, studio_t
from src.studio.routes import _error, _not_found, _page, studio_bp

MODEL_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}$')


def _refused(exc):
    db.session.rollback()
    return _error(exc.key, exc.status, **exc.params)


def _chat_or_404(chat_id):
    chat, project, role = chats.chat_for(chat_id, current_user)
    return chat, project, role


# --- what the page needs ----------------------------------------------------

@studio_bp.route('/api/studio/chat-config', methods=['GET'])
@require_scope('read')
@login_required
def chat_config():
    """The providers (no keys, only whether one is set), the workflows (no prompt text) and image generation."""
    return jsonify({
        'providers': providers.describe(),
        'images': images.describe(),
        'workflows': workflows.public_list(),
        'limits': {'max_attach_bytes': attachments.MAX_ATTACH_BYTES,
                   'max_attachments': attachments.MAX_ATTACHMENTS_PER_MESSAGE,
                   'max_message_chars': chats.MESSAGE_MAX},
        'is_admin': bool(getattr(current_user, 'is_admin', False)),
    })


@studio_bp.route('/api/studio/projects/<int:project_id>/attachables', methods=['GET'])
@require_scope('read')
@login_required
def project_attachables(project_id):
    project, _role = access.project_for(project_id, current_user)
    if project is None:
        return _not_found()
    return jsonify(attachments.attachable(project, current_user))


# --- chats ------------------------------------------------------------------

@studio_bp.route('/api/studio/projects/<int:project_id>/chats', methods=['GET'])
@require_scope('read')
@login_required
def list_project_chats(project_id):
    project, role = access.project_for(project_id, current_user)
    if project is None:
        return _not_found()
    return jsonify({'items': chats.list_chats(project, role, current_user, request.args.get('q', ''))})


@studio_bp.route('/api/studio/projects/<int:project_id>/chats', methods=['POST'])
@require_scope('write')
@login_required
def create_project_chat(project_id):
    project, role = access.project_for(project_id, current_user)
    if project is None:
        return _not_found()
    try:
        chat, opening, web_search = chats.create(project, current_user, request.get_json(silent=True))
    except chats.ChatError as exc:
        return _refused(exc)
    data = chats.to_dict(chat, role, current_user)
    data.update({'opening_message': opening, 'web_search': web_search})
    return jsonify(data), 201


@studio_bp.route('/api/studio/chats/<int:chat_id>', methods=['GET'])
@require_scope('read')
@login_required
def get_chat(chat_id):
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    return jsonify({'chat': chats.to_dict(chat, role, current_user),
                    'messages': chats.message_dicts(chat, current_user)})


@studio_bp.route('/api/studio/chats/<int:chat_id>', methods=['PUT'])
@require_scope('write')
@login_required
def rename_chat(chat_id):
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    if not chats.may_manage(chat, role, current_user):
        return _error('studio.chat.errors.makerOrOwner', 403)
    data = request.get_json(silent=True)
    try:
        chats.rename(chat, (data or {}).get('title') if isinstance(data, dict) else None)
    except chats.ChatError as exc:
        return _refused(exc)
    return jsonify(chats.to_dict(chat, role, current_user))


@studio_bp.route('/api/studio/chats/<int:chat_id>', methods=['DELETE'])
@require_scope('delete')
@login_required
def delete_chat(chat_id):
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    if not chats.may_manage(chat, role, current_user):
        return _error('studio.chat.errors.makerOrOwner', 403)
    try:
        chats.delete(chat)
    except chats.ChatError as exc:
        return _refused(exc)
    return jsonify({'success': True})


@studio_bp.route('/api/studio/chats/<int:chat_id>/stream', methods=['POST'])
@require_scope('process')
@login_required
def stream_chat_message(chat_id):
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    try:
        return chats.start_send(chat, project, current_user, request.get_json(silent=True))
    except (chats.ChatError, attachments.AttachmentError) as exc:
        return _refused(exc)


@studio_bp.route('/api/studio/chats/<int:chat_id>/stop', methods=['POST'])
@require_scope('process')
@login_required
def stop_chat_answer(chat_id):
    """Stop the answer being written; what is there so far is kept, marked "(stopped)"."""
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    return jsonify({'success': True, 'stopping': chats.request_stop(chat)}), 202


@studio_bp.route('/api/studio/chats/<int:chat_id>/regenerate', methods=['POST'])
@require_scope('process')
@login_required
def regenerate_chat_answer(chat_id):
    chat, project, role = _chat_or_404(chat_id)
    if chat is None:
        return _not_found()
    try:
        return chats.start_regenerate(chat, project, current_user, request.get_json(silent=True))
    except chats.ChatError as exc:
        return _refused(exc)


@studio_bp.route('/api/studio/messages/<int:message_id>', methods=['PUT'])
@require_scope('write')
@login_required
def edit_chat_message(message_id):
    from src.studio.models import StudioMessage
    message = db.session.get(StudioMessage, message_id)
    if message is None:
        return _not_found()
    chat, project, role = _chat_or_404(message.chat_id)
    if chat is None:
        return _not_found()
    data = request.get_json(silent=True)
    try:
        chats.edit_last(message, chat, current_user, (data or {}).get('content') if isinstance(data, dict) else None)
    except chats.ChatError as exc:
        return _refused(exc)
    return jsonify({'chat': chats.to_dict(chat, role, current_user),
                    'messages': chats.message_dicts(chat, current_user)})


# --- chat settings (administrators) -----------------------------------------

def _admin_only():
    if not getattr(current_user, 'is_admin', False):
        abort(404)


@studio_bp.route('/studio/settings', methods=['GET'])
@login_required
def chat_settings_page():
    _admin_only()
    return _page('studio/settings.html', studio_t('studio.settings.title'))


@studio_bp.route('/api/studio/settings', methods=['GET'])
@login_required
def get_chat_settings():
    _admin_only()
    return jsonify(_settings_view())


def _settings_view():
    return {'providers': providers.describe(), 'key_env': providers.KEY_ENV,
            'defaults': {name: providers.DEFAULT_MODELS[name] for name in providers.PROVIDERS},
            'images': images.describe(), 'image_model_default': images.DEFAULT_MODEL,
            'image_model_setting': providers.setting(images.MODEL_SETTING) or ''}


@studio_bp.route('/api/studio/settings', methods=['PUT'])
@login_required
def put_chat_settings():
    _admin_only()
    data = request.get_json(silent=True)
    return save_settings(data if isinstance(data, dict) else {}) or jsonify(_settings_view())


def save_settings(data):
    """Stores the choices in ``data``, all or none; the refusal, or None (also for manage_routes.py)."""
    for name in providers.PROVIDERS:
        model_key = f'{name}_model'
        if model_key in data:
            value = data[model_key]
            value = value.strip() if isinstance(value, str) else ''
            if not value:
                providers.clear_setting(model_key)
            elif not MODEL_ID_RE.match(value):
                db.session.rollback()
                return _error('studio.settings.errors.model', 400, provider=providers.LABELS[name])
            else:
                providers.set_setting(model_key, value)
        enabled_key = f'{name}_enabled'
        if enabled_key in data:
            providers.set_setting(enabled_key, '1' if data[enabled_key] else '0')
    if images.MODEL_SETTING in data:
        value = data[images.MODEL_SETTING]
        value = value.strip() if isinstance(value, str) else ''
        if not value:
            providers.clear_setting(images.MODEL_SETTING)
        elif not MODEL_ID_RE.match(value):
            db.session.rollback()
            return _error('studio.settings.errors.imageModel', 400)
        else:
            providers.set_setting(images.MODEL_SETTING, value)
    fields = sorted({f'{name}_{what}' for name in providers.PROVIDERS for what in ('model', 'enabled')}
                    .union({images.MODEL_SETTING}).intersection(data))
    audit.record_in_tx('studio.models.changed', details={'fields': fields})
    db.session.commit()
    return None


@studio_bp.route('/api/studio/settings/models', methods=['GET'])
@login_required
def list_provider_models():
    """Each provider's live model list (only for a provider whose key is set), and OpenAI's image models."""
    _admin_only()
    result = {'errors': {}, 'openai_image': []}
    for name in providers.PROVIDERS:
        result[name] = []
        if not providers.api_key(name):
            continue
        try:
            result[name] = providers.module(name).list_models()
        except Exception as e:  # shown to the administrator, never the key
            result['errors'][name] = studio_message('studio.settings.errors.listFailed',
                                                    error=type(e).__name__)
    if providers.api_key('openai'):
        try:
            result['openai_image'] = images.list_models()
        except Exception as e:
            result['errors']['openai_image'] = studio_message('studio.settings.errors.listFailed',
                                                              error=type(e).__name__)
    return jsonify(result)


@studio_bp.route('/api/studio/settings/test', methods=['POST'])
@login_required
def test_provider():
    """One tiny live request with the given (or the stored) model."""
    _admin_only()
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    return tried(data.get('provider'), data.get('model'))


def tried(name, model):
    """The answer to one small real question to a model: {ok, message} (also for manage_routes.py)."""
    if name not in providers.PROVIDERS:
        return _error('studio.chat.errors.unknownProvider', 400)
    if not providers.api_key(name):
        return jsonify({'ok': False, 'message': studio_message('studio.settings.noKey', env=providers.KEY_ENV[name])})
    model = model.strip() if isinstance(model, str) and model.strip() else providers.model(name)
    if not MODEL_ID_RE.match(model):
        return _error('studio.settings.errors.model', 400, provider=providers.LABELS[name])
    try:
        return jsonify({'ok': True, 'message': providers.module(name).test(model)})
    except Exception as e:
        # A provider that refuses the key may repeat part of it.
        message = redact_secrets(str(getattr(e, 'message', None) or e).replace(providers.api_key(name), ''))
        return jsonify({'ok': False, 'message': f'{type(e).__name__}: {message[:300]}'})
