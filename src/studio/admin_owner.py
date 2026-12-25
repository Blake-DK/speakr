"""A site administrator acts as the owner: STUDIO_ADMINS_AS_OWNERS (default on).

Alex, 2026-11-19: an administrator may do with every project and every
recording what its owner can, recordings in no project included. One function
answers it; every seam in upstream's files and every rule of the studio's own
calls it, so switching the setting off ("false") gives back exactly the
behaviour before it.

What it widens: opening, playing, downloading, editing (title, transcript, the
recording's own notes, summary), regenerating, reprocessing, deleting a
recording, and sharing it with people inside the site; in a project, every
capability its owner has (src/studio/access.py). The project keeps its owner,
the People list is not changed, and an administrator's role stays ADMIN.

What stays the owner's alone: public share links, the owner's tags and
folders (and so moving a recording between folders or projects), merging,
speaker names and profiles, and the job list. Viewer-keyed state (star,
inbox, archive, an administrator's own notes on a recording) stays the
viewer's. The one account that another site works with (STUDIO_SITE_ACCOUNT)
is the exception for star, inbox, archive and tags, and may merge through the
studio's route (src/studio/engine.py).

For a recording the rule is one question, ``may``, asked by Speakr's own access
module (src/services/recording_access.py) for every effect of its table: OWNERS_EFFECTS
is what the administrator may cause, OWNERS_ALONE what they may not. An effect
upstream adds is in neither until somebody decides, and is refused meanwhile
(tests/studio/test_admin_owner.py fails until then). Speakr asks the same table
for API v1, so an administrator's API token reaches as far as the administrator
does, within its scopes (STUDIO.md, "An administrator acts as the owner").

STUDIO_ADMINS_SEE_RECORDINGS (src/studio/admin_access.py) is separate: it makes
every administrator a member of every project's Speakr group. With this
setting on that membership is no longer needed for access.
"""

import os

from src.database import db
from src.services import recording_access as effects

SETTING = 'STUDIO_ADMINS_AS_OWNERS'
SITE_ACCOUNT = 'STUDIO_SITE_ACCOUNT'
_OFF = ('0', 'false', 'no', 'off')


def enabled():
    return os.environ.get(SETTING, '').strip().lower() not in _OFF


# What an administrator may cause on another person's recording as its owner could.
OWNERS_EFFECTS = frozenset({
    effects.VIEW, effects.PLAY, effects.ASK_MODEL, effects.OWN_STATE, effects.PERSONAL_TAG,
    effects.EDIT, effects.DELETE_EVENT, effects.REPROCESS, effects.RESET, effects.SEE_TRIM, effects.TRIM,
    effects.SEE_SHARES, effects.SHARE_USER, effects.KEEPING, effects.ADD_FILE, effects.REMOVE_FILE,
    effects.INDEX, effects.DELETE_AUDIO, effects.DELETE,
})
# What stays the owner's (and, as upstream has it, an editor's or the maker's of a share, a link or a job).
OWNERS_ALONE = frozenset({
    effects.NAME_SPEAKERS, effects.ORDER_TAGS, effects.GROUP_TAG, effects.SHARE_GROUP, effects.UNSHARE_GROUP,
    effects.MOVE, effects.MERGE, effects.PUBLIC_LINK, effects.CHANGE_LINK, effects.CHANGE_SHARE,
    effects.LOWER_SHARE, effects.OWN_JOB, effects.END_JOB,
})


def is_admin(user):
    return bool(user is not None and getattr(user, 'is_authenticated', True) and getattr(user, 'is_admin', False))


def acts_as_owner(user, owner_id):
    """True when this administrator acts as the owner of something owned by owner_id, not their own.
    Something with no owner (owner_id None, upstream's #581) is nobody's, for an administrator too.
    user may be an id: a background job knows no more of who asked for it (job_actions.may_run)."""
    if isinstance(user, int):
        from src.models import User
        user = db.session.get(User, user)
    if not enabled() or not is_admin(user) or owner_id is None:
        return False
    return getattr(user, 'id', None) != owner_id


def on_recording(user, recording):
    """acts_as_owner for a recording (None: False)."""
    return recording is not None and acts_as_owner(user, getattr(recording, 'user_id', None))


def may(user, recording, effect):
    """Whether this administrator may cause effect (src/services/recording_access.py) on another
    person's recording. False means only that this rule does not allow it: a share may."""
    return effect in OWNERS_EFFECTS and on_recording(user, recording)


# --- the account of another site --------------------------------------------
# Many people work through it, so nothing it does is one person's own view.

def is_site_account(user):
    """Whether this is the administrator account another site works with (STUDIO_SITE_ACCOUNT, its
    username; unset: there is none, and nothing below changes anything)."""
    name = os.environ.get(SITE_ACCOUNT, '').strip()
    return bool(name) and enabled() and is_admin(user) and getattr(user, 'username', None) == name


def marks_on_recording(user, recording):
    """Star, inbox and archive of this account are the recording's own, those its owner sees and sets
    (the marked lines in src/services/recording_state.py). Everybody else keeps marks of their own."""
    return on_recording(user, recording) and is_site_account(user)


def _site_account_id():
    from flask import g, has_app_context
    name = os.environ.get(SITE_ACCOUNT, '').strip()
    if not name or not enabled() or not has_app_context():
        return None
    if '_studio_site_account' not in g or g._studio_site_account[0] != name:
        from src.models import User
        found = User.query.filter_by(username=name, is_admin=True).with_entities(User.id).first()
        g._studio_site_account = (name, found[0] if found else None)
    return g._studio_site_account[1]


def display_tags(recording, viewer, shown):
    """The tags to show (the marked line in Recording.get_display_tags): the account of another site
    sees all, and everybody who can open the recording sees the ones that account put on it.
    Only for display: prompts and defaults read Speakr's own get_visible_tags."""
    if viewer is None:
        return shown
    if is_site_account(viewer):
        return list(recording.tags or [])
    site = _site_account_id()
    if site is None:
        return shown
    ids = {tag.id for tag in shown}
    return [tag for tag in (recording.tags or [])
            if tag.id in ids or (tag.group_id is None and tag.user_id == site)]


def page_flags(rec_dict, recording, user, owner=None):
    """The recording's flags for the page, so every control the server now allows shows and nothing
    it refuses does: edit, delete and sharing inside the site, the owner's name; public links,
    tags, folders and speakers stay the owner's (studio_admin_as_owner tells the page)."""
    if not on_recording(user, recording):
        return rec_dict
    if owner is None:
        from src.database import db
        from src.models import User
        owner = db.session.get(User, recording.user_id)
    name = (getattr(owner, 'name', None) or getattr(owner, 'username', None)) if owner is not None else None
    rec_dict['can_edit'] = True
    rec_dict['can_delete'] = True
    rec_dict['studio_admin_as_owner'] = True
    rec_dict['owner_username'] = name
    info = dict(rec_dict.get('share_info') or {})
    info.update({'can_edit': True, 'can_reshare': True, 'owner_username': name})
    rec_dict['share_info'] = info
    return rec_dict


def uploads_into(user, folder):
    """Whether an administrator may put a new recording of their own into this folder: the folder of
    somebody else's project (its owner may, and so may the administrator)."""
    from src.studio.models import StudioProject
    return (folder is not None and acts_as_owner(user, folder.user_id)
            and StudioProject.query.filter_by(folder_id=folder.id).first() is not None)


def named_ids(user_id, filters):
    """The recordings a search names itself (filters['recording_ids']), when an administrator acting as
    the owner asks: they may open each of them by its id, so they may search it too. Otherwise none."""
    named = (filters or {}).get('recording_ids')
    if not named or not enabled():
        return set()
    from src.models import Recording, User
    if not is_admin(db.session.get(User, user_id)):
        return set()
    return {rid for (rid,) in db.session.query(Recording.id).filter(Recording.id.in_(named),
                                                                     Recording.user_id.isnot(None))}


def named_recordings(user_id, filters, listed):
    """``listed``, Speakr's own condition on Recording for what a search may read, and named_ids."""
    ids = named_ids(user_id, filters)
    if not ids:
        return listed
    from src.models import Recording
    return db.or_(listed, Recording.id.in_(ids))


def from_others(user, show_shared, listed):
    """The SQL condition on Recording the main list starts from: ``listed``, Speakr's own, and for an
    administrator acting as the owner every recording that has an owner under "From others"
    (shared=true, which then leaves their own out). The default list stays their own and what is
    shared with them."""
    if not show_shared or not enabled() or not is_admin(user):
        return listed
    from src.models import Recording
    return Recording.user_id.isnot(None)
