"""Who wrote something, when another site writes it with one key.

Another site can use the studio's routes with an API key of one site
administrator (STUDIO.md, "What another site can do with a key"). It names the
person behind a request in the X-Studio-By header; the name is stored beside
the row (``by_name``) and shown as its author instead of the key's account.

The name is only a name: it gives no access and changes no rule. It is read
only from a request that an administrator's API key signed. A browser, or
anybody else's key, cannot sign with another person's name.
"""

from urllib.parse import unquote

from flask import has_request_context, request
from flask_login import current_user

from src.database import db

HEADER = 'X-Studio-By'
MAX_LENGTH = 100


def by_name():
    """The name in the request's X-Studio-By header when it counts, else None.

    Plain text, or percent-encoded UTF-8 for letters a header cannot carry.
    """
    from src.utils.token_auth import is_token_request
    if not has_request_context():
        return None
    value = request.headers.get(HEADER)
    if not value or not is_token_request() or not getattr(current_user, 'is_admin', False):
        return None
    text = unquote(value, errors='replace')
    text = ' '.join(''.join(ch if ch.isprintable() else ' ' for ch in text).split())
    return text[:MAX_LENGTH].strip() or None


def usernames(ids):
    """{user id: username} of the accounts among ids that still exist."""
    from src.models import User
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.session.query(User.id, User.username).filter(User.id.in_(ids)).all())
