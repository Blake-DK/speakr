"""Projects: creating, describing and changing them, and the recordings they hold.

The routes in src/studio/routes.py stay thin and call these functions; every
check of who may do what is in src/studio/access.py.
"""

import logging
from datetime import datetime

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.database import db
from src.studio import access, admin_access, admin_owner, sharing

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 200
MAX_TEXT_LENGTH = 20_000
MAX_HINT_LENGTH = 2_000


class ProjectError(Exception):
    """A refused change; ``key`` names the studio string for it."""

    def __init__(self, key, status=400, **params):
        super().__init__(key)
        self.key = key
        self.status = status
        self.params = params


def _text(data, field, limit, required=False):
    value = data.get(field, '')
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ProjectError('studio.errors.fieldInvalid', field=field)
    value = value.strip()
    if required and not value:
        raise ProjectError('studio.errors.nameRequired')
    if len(value) > limit:
        raise ProjectError('studio.errors.fieldTooLong', field=field, max=limit)
    return value


def _language(value):
    """The language of the project's recordings as Speakr's folders keep it: a code, None for "find out"."""
    from src.utils.language import normalize_language_code
    if value is None or (isinstance(value, str) and value.strip().lower() in ('', 'auto')):
        return None
    code = normalize_language_code(value) if isinstance(value, str) else None
    if code is None:
        raise ProjectError('studio.errors.fieldInvalid', field='language')
    return code


def create(owner, data):
    """A new private project with its own folder. Commits."""
    from src.studio.models import StudioProject
    if not isinstance(data, dict):
        raise ProjectError('studio.errors.nameRequired')
    project = StudioProject(
        owner_id=owner.id,
        name=' '.join(_text(data, 'name', MAX_NAME_LENGTH, required=True).split()),
        logline=_text(data, 'logline', MAX_TEXT_LENGTH),
        notes=_text(data, 'notes', MAX_TEXT_LENGTH),
    )
    db.session.add(project)
    db.session.flush()
    sharing.make_folder(project,
                        hotwords=_text(data, 'hotwords', MAX_HINT_LENGTH),
                        initial_prompt=_text(data, 'initial_prompt', MAX_HINT_LENGTH))
    # With STUDIO_ADMINS_SEE_RECORDINGS on, its group and the admins' memberships now.
    admin_access.project_changed(project)
    db.session.commit()
    return project


def update(project, caps, data):
    """Change what the request sends that the viewer may change. Commits."""
    if not isinstance(data, dict):
        data = {}
    if 'name' in data:
        if not caps['rename']:
            raise ProjectError('studio.errors.ownerOnly', 403)
        name = ' '.join(_text(data, 'name', MAX_NAME_LENGTH, required=True).split())
        if name != project.name:
            project.name = name
            sharing.rename_folder(project)
    for field in ('logline', 'notes'):
        if field in data:
            if not caps['edit_details']:
                raise ProjectError('studio.errors.ownerOnly', 403)
            setattr(project, field, _text(data, field, MAX_TEXT_LENGTH))
    if 'hotwords' in data or 'initial_prompt' in data:
        if not caps['edit_hints']:
            raise ProjectError('studio.errors.ownerOnly', 403)
        folder = access.project_folder(project)
        hotwords = _text(data, 'hotwords', MAX_HINT_LENGTH) if 'hotwords' in data else (
            (folder.default_hotwords or '') if folder else '')
        prompt = _text(data, 'initial_prompt', MAX_HINT_LENGTH) if 'initial_prompt' in data else (
            (folder.default_initial_prompt or '') if folder else '')
        sharing.set_hints(project, hotwords, prompt)
    if 'language' in data:
        if not caps['edit_hints']:
            raise ProjectError('studio.errors.ownerOnly', 403)
        code = _language(data['language'])
        sharing.ensure_folder(project).default_language = code
    project.updated_at = datetime.utcnow()
    db.session.commit()
    return project


def _owner_name(project):
    from src.models import User
    owner = db.session.get(User, project.owner_id)
    return owner.username if owner else None


def _iso(value):
    return value.isoformat() + 'Z' if value else None


# --- recently opened --------------------------------------------------------

def record_visit(project, user):
    """Note that the user opened the project's page now. Commits; never fails the page."""
    from src.studio.models import StudioProjectVisit
    now = datetime.utcnow()
    try:
        changed = StudioProjectVisit.query.filter_by(user_id=user.id, project_id=project.id).update(
            {'opened_at': now}, synchronize_session=False)
        if not changed:
            db.session.add(StudioProjectVisit(user_id=user.id, project_id=project.id, opened_at=now))
        db.session.commit()
    except IntegrityError:
        # Another request of the same person made the row first (two tabs).
        db.session.rollback()
        try:
            StudioProjectVisit.query.filter_by(user_id=user.id, project_id=project.id).update(
                {'opened_at': now}, synchronize_session=False)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.warning("A studio project visit could not be recorded")
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("A studio project visit could not be recorded")


def opened_times(user):
    """{project id: when the user last opened it}."""
    from src.studio.models import StudioProjectVisit
    rows = db.session.query(StudioProjectVisit.project_id, StudioProjectVisit.opened_at).filter(
        StudioProjectVisit.user_id == user.id)
    return {project_id: opened_at for project_id, opened_at in rows}


def ordered_for(user):
    """[(project, opened_at)]: the projects the user may see, the most recently opened first.

    Projects the user never opened follow, newest first. The project switcher
    and the Projects list use this one order.
    """
    opened = opened_times(user)
    visible = access.visible_projects(user)  # newest first
    seen = sorted((p for p in visible if p.id in opened), key=lambda p: (opened[p.id], p.id), reverse=True)
    unseen = [p for p in visible if p.id not in opened]
    return [(p, opened.get(p.id)) for p in seen + unseen]


def switcher_item(project, user, opened_at):
    """A project as the project switcher shows it: the name and who it belongs to, nothing heavier."""
    role = access.role_of(project, user)
    return {
        'id': project.id,
        'name': project.name,
        'role': role,
        'shared': bool(access.member_ids(project)),
        'owner_name': _owner_name(project) if role != access.OWNER else None,
        'opened_at': _iso(opened_at),
        'url': f'/studio/projects/{project.id}',
    }


def summary(project, user, opened_at=None):
    """A project as the Projects list shows it."""
    from src.studio.models import StudioMaterial
    role = access.role_of(project, user)
    visible, hidden = split_recordings(project, user)
    return {
        'id': project.id,
        'name': project.name,
        'logline': project.logline or '',
        'owner_id': project.owner_id,
        'owner_name': _owner_name(project),
        'role': role,
        'shared': bool(access.member_ids(project)),
        'material_count': StudioMaterial.query.filter_by(project_id=project.id).count(),
        'recording_count': len(visible),
        # Recordings in the project that the viewer cannot open, and whose they
        # are, so the card never says "0 recordings" for a project that has some.
        'hidden_recordings': hidden_summary(hidden),
        'created_at': _iso(project.created_at),
        'opened_at': _iso(opened_at),
    }


def detail(project, role, user):
    """A project as its home page shows it."""
    from src.services import user_lookup
    folder = access.project_folder(project)
    return {
        'id': project.id,
        'name': project.name,
        'logline': project.logline or '',
        'notes': project.notes or '',
        'hotwords': (folder.default_hotwords or '') if folder else '',
        'initial_prompt': (folder.default_initial_prompt or '') if folder else '',
        'language': (folder.default_language or '') if folder else '',
        'owner_id': project.owner_id,
        'owner_name': _owner_name(project),
        'role': role,
        'folder_id': folder.id if folder else None,
        'folder_name': folder.name if folder else None,
        # Every project gets a folder when it is made, so no folder means it was
        # deleted in Speakr's folder screen (PostgreSQL has nulled the id by then).
        'folder_missing': folder is None,
        'people': sharing.people(project),
        'sharing_enabled': access.sharing_enabled(),
        # STUDIO_ADMINS_SEE_RECORDINGS: the site's administrators can open its recordings too.
        'admins_see_recordings': admin_access.active(),
        'admins_as_owners': admin_owner.enabled(),
        'user_search_scope': user_lookup.search_scope(),
        'can': access.capabilities(project, role, user),
        'created_at': project.created_at.isoformat() + 'Z' if project.created_at else None,
        'updated_at': project.updated_at.isoformat() + 'Z' if project.updated_at else None,
    }


# --- recordings -------------------------------------------------------------

def for_a_list():
    """Loader options for recordings that recording_list shows: tags once for all, the long texts not at all."""
    from sqlalchemy.orm import defer, selectinload
    from src.models import Recording, RecordingTag
    return (selectinload(Recording.tag_associations).joinedload(RecordingTag.tag),
            defer(Recording.transcription), defer(Recording.summary))


def split_recordings(project, user):
    """(the recordings in the project's folder that Speakr lets the user open, the others), newest first."""
    from src.services import recording_access
    from src.models import Recording
    folder = access.project_folder(project)
    if folder is None:
        return [], []
    rows = Recording.query.options(*for_a_list()).filter(Recording.folder_id == folder.id).order_by(
        Recording.created_at.desc(), Recording.id.desc()).all()
    visible, hidden = [], []
    for row in rows:
        (visible if recording_access.can(user, row, recording_access.VIEW) else hidden).append(row)
    return visible, hidden


def has_recordings(project):
    """Whether any recording is in the project's folder, whoever may open it."""
    from src.models import Recording
    folder = access.project_folder(project)
    return folder is not None and db.session.query(
        db.session.query(Recording.id).filter(Recording.folder_id == folder.id).exists()).scalar()


def visible_recordings(project, user):
    """The recordings in the project's folder that Speakr lets the user open, newest first."""
    return split_recordings(project, user)[0]


def hidden_summary(hidden):
    """{count, owners}: how many recordings the viewer cannot open, and the usernames of their owners."""
    from src.models import User
    owner_ids = {r.user_id for r in hidden if r.user_id}
    names = sorted(u.username for u in User.query.filter(User.id.in_(owner_ids)).all()) if owner_ids else []
    return {'count': len(hidden), 'owners': names}


def _own_states(rows, user):
    """{recording id: (inbox, star, archive)} as this person has set them: Speakr keeps them per person,
    and the account of another site has the recording's own (admin_owner.marks_on_recording)."""
    from src.models import SharedRecordingState
    from src.services import recording_access
    own = {r.id for r in rows if recording_access.is_owner(r, user) or admin_owner.marks_on_recording(user, r)}
    others = [r.id for r in rows if r.id not in own]
    kept = {s.recording_id: s for s in SharedRecordingState.query.filter(
        SharedRecordingState.user_id == user.id, SharedRecordingState.recording_id.in_(others)).all()} if others else {}
    states = {}
    for r in rows:
        if r.id in own:
            states[r.id] = (bool(r.is_inbox), bool(r.is_highlighted), bool(r.is_archived))
        else:
            state = kept.get(r.id)  # none yet: in the inbox, as Speakr has it
            states[r.id] = (state.is_inbox is not False, bool(state.is_highlighted), bool(state.is_archived)) \
                if state else (True, False, False)
    return states


def _same_files(rows, user):
    """{recording id: ids of the others with the same audio file, whoever added them, that the user may open}."""
    from sqlalchemy.orm import load_only
    from src.models import Recording
    from src.services import recording_access
    hashes = {r.file_hash for r in rows if r.file_hash}
    if not hashes:
        return {}
    same = Recording.query.options(load_only(Recording.id, Recording.user_id, Recording.file_hash)).filter(
        Recording.file_hash.in_(hashes)).all()
    may_open = recording_access.allowed_ids(same, user, recording_access.VIEW)
    by_hash = {}
    for r in same:
        if r.id in may_open:
            by_hash.setdefault(r.file_hash, []).append(r.id)
    return {r.id: sorted(i for i in by_hash.get(r.file_hash, ()) if i != r.id) for r in rows if r.file_hash}


def tag_list(tags):
    """Tags as API v1 gives them."""
    return [{'id': t.id, 'name': t.name, 'color': t.color} for t in tags]


def recording_list(user, rows):
    """Recordings as the project page and another site's lists show them."""
    from src.services import recording_access
    from src.models import User
    from src.services.recording_list import group_ids_of
    from src.studio.engine import short_error
    states = _own_states(rows, user)
    duplicates = _same_files(rows, user)
    group_ids = group_ids_of(user, rows)
    owners = {u.id: u.username for u in User.query.filter(User.id.in_({r.user_id for r in rows if r.user_id})).all()}
    return [{
        'id': r.id,
        'title': r.title or r.original_filename or '',
        'status': r.status,
        'created_at': r.created_at.isoformat() + 'Z' if r.created_at else None,
        'meeting_date': r.meeting_date.isoformat() if r.meeting_date else None,
        'duration_seconds': r.audio_duration_seconds,
        'owner_name': owners.get(r.user_id),
        'is_mine': recording_access.is_owner(r, user),
        'is_inbox': states[r.id][0],
        'is_highlighted': states[r.id][1],
        'is_archived': states[r.id][2],
        'deletion_exempt': bool(r.deletion_exempt),
        'mime_type': r.mime_type,
        'error': short_error(r),
        'duplicates': duplicates.get(r.id, []),
        'tags': tag_list(r.get_display_tags(user, group_ids)),
        'can_edit': recording_access.can(user, r, recording_access.EDIT),  # may replace the transcript (a Teams import)
        'url': f'/recordings/{r.id}',
    } for r in rows]


def recording_for_voice(project, user, recording_id):
    """A recording of the project the user may open, for a voice reference, else ProjectError."""
    if isinstance(recording_id, bool) or not isinstance(recording_id, int):
        raise ProjectError('studio.voice.errors.recording', 404)
    for recording in visible_recordings(project, user):
        if recording.id == recording_id:
            return recording
    raise ProjectError('studio.voice.errors.recording', 404)


def recording_titles(ids, user):
    """{id: title} of the recordings among ids that the user may open."""
    from src.services import recording_access
    from src.models import Recording
    ids = [i for i in ids if i]
    if not ids:
        return {}
    return {r.id: (r.title or r.original_filename or '') for r in Recording.query.filter(Recording.id.in_(ids)).all()
            if recording_access.can(user, r, recording_access.VIEW)}
