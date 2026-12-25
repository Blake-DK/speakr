"""Running the site from another one: its models, what they cost, its queue, automatic deletion and its log.

The routes are in manage_routes.py, all under ``/api/studio/manage/`` and all
behind the token scope ``manage``. That scope is explicit (EXPLICIT_SCOPES in
src/models/api_token.py): a token has it only when its list names it, a full
token has not, and only an administrator signed in to the browser can make one.
Everything here is what the admin pages already do, through the same services.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from flask import current_app
from flask_login import current_user

from src.database import db
from src.services import audit
from src.studio import admin_owner, images, providers
from src.studio.projects import ProjectError

SCOPE = 'manage'
MAX_MONTHS = 24
MAX_JOBS = 100
MAX_LOG_LINES = 200
# Fewer days could empty the site overnight because of one mistyped digit.
MIN_DAYS = 14
MAX_DAYS = 3650
MODES = {'sound': 'audio_only', 'all': 'full_recording'}
JOB_STATES = {'queued': 'waiting', 'processing': 'running', 'failed': 'failed', 'completed': 'done'}
CLEARABLE = {'done': 'completed', 'failed': 'failed'}


def key_refusal(scopes_value):
    """The 403 for a new token that may not have the scope, or None (called by src/api/tokens.py)."""
    if scopes_value is None or SCOPE not in json.loads(scopes_value):
        return None
    from src.studio.routes import _error
    from src.utils.token_auth import is_token_request
    if is_token_request() or not getattr(current_user, 'is_admin', False):
        return _error('studio.errors.manageKey', 403)
    return None


# --- models ----------------------------------------------------------------------

def _offers(fetch):
    """The names a maker lists for the site's key; none when it cannot be asked."""
    try:
        return [m['id'] for m in fetch()]
    except Exception as exc:
        # Not the text of the error: a maker may repeat part of the key in it.
        current_app.logger.warning('The list of models could not be read: %s', type(exc).__name__)
        return []


def _transcription_model():
    from src.services import asr_config
    chosen = asr_config.default_profile_id()
    profile = asr_config.get_model(chosen) if chosen else asr_config.environment_profile()
    return asr_config._profile_model(profile) if profile else ''


def _fixed_models():
    """Which model does what in Speakr itself. Names only: no address and no key."""
    from src.config import settings_spec
    from src.services import embeddings, llm_config
    text, chat, translation = (
        config.get('model_name') if config.get('configured') else ''
        for config in map(llm_config.resolve_config, ('text', 'chat', 'translation')))
    uses = (('summary', text), ('title', text), ('speakers', text), ('events', text), ('chat', chat),
            ('translation', translation), ('transcription', _transcription_model()),
            ('embedding', embeddings.EMBEDDING_MODEL if settings_spec.ENABLE_INQUIRE_MODE.read() else ''))
    return [{'use': use, 'model': model} for use, model in uses if model]


def models():
    asked = {name: providers.module(name).list_models for name in providers.PROVIDERS if providers.api_key(name)}
    if providers.api_key('openai'):
        asked['picture'] = images.list_models
    app = current_app._get_current_object()

    def ask(fetch):
        with app.app_context():
            return _offers(fetch)
    with ThreadPoolExecutor(max_workers=max(1, len(asked))) as pool:
        offers = dict(zip(asked, pool.map(ask, asked.values())))
    return {
        'makers': [{'id': name, 'label': row['label'], 'enabled': row['enabled'], 'has_key': row['has_key'],
                    'model': row['model'], 'default_model': providers.usual_model(name),
                    'offers': offers.get(name, [])}
                   for name, row in providers.describe().items()],
        'picture': {'model': images.model(), 'default_model': images.DEFAULT_MODEL,
                    'has_key': bool(providers.api_key('openai')), 'offers': offers.get('picture', [])},
        'fixed': _fixed_models(),
    }


def model_settings(data):
    """The request as the settings page sends it (chat_routes.save_settings)."""
    makers = data.get('makers', [])
    if not isinstance(makers, list) or not all(isinstance(m, dict) for m in makers):
        raise ProjectError('studio.errors.fieldInvalid', field='makers')
    out = {}
    for maker in makers:
        if maker.get('id') not in providers.PROVIDERS:
            raise ProjectError('studio.chat.errors.unknownProvider')
        if 'enabled' in maker:
            if not isinstance(maker['enabled'], bool):
                raise ProjectError('studio.errors.fieldInvalid', field='enabled')
            out[f"{maker['id']}_enabled"] = maker['enabled']
        if 'model' in maker:
            out[f"{maker['id']}_model"] = maker['model']
    if 'picture_model' in data:
        out[images.MODEL_SETTING] = data['picture_model']
    if any(not isinstance(value, (str, bool)) for value in out.values()):
        raise ProjectError('studio.errors.fieldInvalid', field='model')
    return out


# --- use and limits --------------------------------------------------------------

def _limits(user):
    """A person's monthly limits; None: no limit. Kept in seconds, shown in minutes begun."""
    from src.services import budget
    seconds = budget.limit_of(user, budget.TRANSCRIPTION) or 0
    return {'account_id': user.id, 'name': user.username, 'monthly_tokens': budget.limit_of(user, budget.TOKENS),
            'monthly_minutes': -(-seconds // 60) or None}


def usage(months):
    """Per month, the current one first, what each account used by Speakr's own count."""
    from src.models import User
    from src.services import budget
    users = User.query.order_by(User.username).all()
    names = {user.id: user.username for user in users}
    rows, first = [], date.today().replace(day=1)
    for _ in range(months):
        used = budget.usage_by_user(today=first)
        rows.append({'month': first.strftime('%Y-%m'), 'used': [
            {'account_id': uid, 'name': names.get(uid, ''), 'tokens': row['tokens'], 'token_cost': row['token_cost'],
             'minutes': round(row['seconds'] / 60, 1), 'minute_cost': row['transcription_cost']}
            for uid, row in sorted(used.items())]})
        first = (first - timedelta(days=1)).replace(day=1)
    return {'months': rows, 'limits': [_limits(user) for user in users]}


def set_limits(user_id, data):
    from src.api.admin import _limit_value
    from src.models import User
    from src.utils.request_body import DB_INT_MAX
    user = db.session.get(User, user_id)
    if user is None:
        return None
    changed = []
    for name, field, unit in (('monthly_tokens', 'monthly_token_budget', 1),
                              ('monthly_minutes', 'monthly_transcription_budget', 60)):
        if name not in data:
            continue
        try:
            value = _limit_value(data[name])
        except ValueError:
            raise ProjectError('studio.errors.limit') from None
        value = value * unit if value else None
        if value and value > DB_INT_MAX:
            raise ProjectError('studio.errors.limit')
        if getattr(user, field) != value:
            setattr(user, field, value)
            changed.append(field)
    if changed:
        audit.record_in_tx('admin.user.changed', target_user_id=user.id, details={'fields': sorted(changed)})
    db.session.commit()
    return _limits(user)


# --- the queue -------------------------------------------------------------------

def _titles(recording_ids):
    """id -> title of the recordings this administrator may open."""
    from src.models import Recording
    ids = {i for i in recording_ids if i is not None}
    if not ids:
        return {}
    found = db.session.query(Recording.id, Recording.user_id, Recording.title).filter(Recording.id.in_(ids))
    return {rid: title or '' for rid, owner_id, title in found
            if owner_id == current_user.id or admin_owner.acts_as_owner(current_user, owner_id)}


def jobs():
    """The newest hundred: running, then waiting, then failed and done."""
    from src.services import admin_jobs
    found = admin_jobs.list_page(admin_jobs.parse_filters({}), per_page=MAX_JOBS)['jobs']
    titles = _titles(job['recording_id'] for job in found)
    return [{'id': job['id'], 'recording_id': job['recording_id'], 'title': titles.get(job['recording_id'], ''),
             'kind': job['job_type'], 'state': JOB_STATES.get(job['status'], 'waiting'), 'error': job['error'] or '',
             'since': job['completed_at'] or job['started_at'] or job['created_at']} for job in found]


# --- automatic deletion ----------------------------------------------------------

def _due():
    """How many recordings the rule would take now, by the conditions of retention.process_auto_deletion."""
    from src.config import startup
    from src.models import Recording
    from src.models.recording_status import SETTLED_STATUSES
    from src.services import retention
    if not startup.scheduled_deletion_due():
        return 0
    found = Recording.query.filter(Recording.status.in_(SETTLED_STATUSES))
    if retention.DELETION_MODE == 'audio_only':
        found = found.filter(Recording.audio_deleted_at.is_(None))
    ids, now, due = [i for (i,) in found.with_entities(Recording.id)], datetime.utcnow(), 0
    for recording in retention._in_batches(found.options(*retention.deferred_long_columns()), ids):
        days = retention.get_retention_days_for_recording(recording)
        if days and recording.created_at < now - timedelta(days=days) \
                and not retention.is_recording_exempt_from_deletion(recording):
            due += 1
    return due


def deletion():
    from src.services import retention
    enabled = bool(retention.ENABLE_AUTO_DELETION)
    return {'enabled': enabled, 'days': retention.GLOBAL_RETENTION_DAYS or 0,
            'mode': next(mode for mode, stored in MODES.items() if stored == retention.DELETION_MODE),
            'due': _due() if enabled else None}


def set_deletion(data):
    from src.utils import system_settings
    enabled, days, mode = data.get('enabled'), data.get('days'), data.get('mode')
    if not isinstance(enabled, bool):
        raise ProjectError('studio.errors.fieldInvalid', field='enabled')
    if mode not in MODES:
        raise ProjectError('studio.errors.deletionMode')
    if isinstance(days, bool) or not isinstance(days, int) or not (MIN_DAYS if enabled else 0) <= days <= MAX_DAYS:
        raise ProjectError('studio.errors.deletionDays', min=MIN_DAYS, max=MAX_DAYS)
    changes = [('global_retention_days', days), ('deletion_mode', MODES[mode])]
    # Each is saved by itself: the switch goes last when it turns on and first when it turns off,
    # so that the rule never runs with the days or the mode of before.
    changes.insert(len(changes) if enabled else 0, ('enable_auto_deletion', enabled))
    for key, value in changes:
        before = system_settings.get(key)
        if before != value:
            audit.setting_changed(key, before, value)
        system_settings.save(key, system_settings.clean(key, value))
    return deletion()


# --- the log ---------------------------------------------------------------------

def _what(row):
    """'admin.job.retried' as words, and how it ended when it did not succeed."""
    words = row['event'].replace('.', ' ').replace('_', ' ')
    return words if row['outcome'] == 'success' else f"{words} ({row['outcome']})"


def log(limit, before_id):
    from src.models import User
    audit.flush(timeout=5.0)
    rows, _older, _newer = audit.page({}, before_id=before_id, limit=limit)
    # Reading the log is an event of the log, as on the admin page.
    audit.record('audit.viewed', details={'filters': []}, dedup=audit.DEDUP_VIEW)
    ids = {row[name] for row in rows for name in ('actor_user_id', 'target_user_id')} - {None}
    names = dict(db.session.query(User.id, User.username).filter(User.id.in_(ids))) if ids else {}
    titles = _titles(row['recording_id'] for row in rows)

    def account(user_id):
        return names.get(user_id) or f'deleted account {user_id}'

    def on(row):
        details = row['details'] if isinstance(row['details'], dict) else {}
        if row['recording_id'] is not None:
            title = titles.get(row['recording_id'])
            return f"{title} (recording {row['recording_id']})" if title else f"recording {row['recording_id']}"
        if details.get('project_id') is not None:
            return f"project {details['project_id']}"
        if row['target_user_id'] not in (None, row['actor_user_id']):
            return account(row['target_user_id'])
        return str(details.get('key') or '')
    return [{'id': row['id'], 'at': f"{row['created_at']}Z", 'what': _what(row), 'on': on(row),
             'who': (account(row['actor_user_id']) if row['actor_user_id'] is not None
                     else row['actor_kind'].replace('_', ' '))} for row in rows]
