"""Signing in and out when the provider does all of it.

With single sign-on on and password sign-in off, the sign-in page holds one
button that leads anywhere. ``GET /login`` presses it for the person, and
keeps ``next``. The page itself still shows:

- when there is something to read: any flashed message except "log in to
  continue", which Speakr flashes on every way to ``/login``. A failed sign-in
  comes back to ``/login`` with its message, so it cannot go round in circles;
- after a sign-out, until somebody has signed in again. Going on at once would
  sign the same person straight back in, and Speakr's own script on this page
  first has to clear what the account left in the browser;
- with ``/login?admin=1``: an administrator's password works even when password
  sign-in is off (Speakr's rule), and its form is on this page.

After a sign-out, or a sign-in that was refused, the cookie ``studio_ask_account``
makes the next sign-in ask which account to use. It holds no data. A site that
shares this address and signs people out of this app too may set the same
cookie.

``authorize_params()`` adds that question to the request to the provider, or
else a hint of who is signing in, taken from the header a reverse proxy with a
sign-in of its own adds (``Remote-Email``). The hint fills in a name on the
provider's page and nothing more: who somebody is comes from the provider's
answer alone. Both go to Microsoft only. Another provider may read a hint as a
typed name and ask for a password.

``STUDIO_SIGN_OUT_URL``: a path on this address where a sign-out goes on to,
for a site that shares the address and has a sign-in of its own. It should end
on ``/login``. Empty: ``/login`` at once, as Speakr has it.
"""

import os
import re
from urllib.parse import urlsplit

from flask import redirect, request, session, url_for
from flask_login import current_user

from src.auth.sso import get_sso_config, is_sso_enabled
from src.studio.landing import SIGN_IN_ENDPOINTS
from src.utils import is_safe_url
from src.utils.localization import translate

ASK_ACCOUNT_COOKIE = 'studio_ask_account'
ASK_ACCOUNT_SECONDS = 90 * 24 * 3600
# Speakr's own mark of a sign-out: SIGNED_OUT_COOKIE in src/api/auth.py.
SIGNED_OUT_COOKIE = 'speakr_signed_out'
SIGN_OUT_SETTING = 'STUDIO_SIGN_OUT_URL'

MICROSOFT_HOST = 'login.microsoftonline.com'
_EMAIL_RE = re.compile(r'[^@\s]{1,64}@[^@\s]{1,189}')


def go_on_to_the_provider():
    """before_app_request: from the sign-in page to the provider, else None."""
    if request.endpoint != 'auth.login' or request.method != 'GET' or 'admin' in request.args:
        return None
    if ASK_ACCOUNT_COOKIE in request.cookies or SIGNED_OUT_COOKIE in request.cookies:
        return None
    if not is_sso_enabled() or not get_sso_config()['disable_password_login'] or current_user.is_authenticated:
        return None
    expected = translate('server.flash.loginRequired')
    if any(message != expected for _category, message in session.get('_flashes', [])):
        return None
    session.pop('_flashes', None)
    response = redirect(url_for('auth.sso_login', next=request.args.get('next')))
    # The same address answers differently a moment later.
    response.headers['Cache-Control'] = 'no-store'
    return response


def mark_the_sign_out(response):
    """after_app_request: ask for the account next time, or stop asking; and where a sign-out goes on to."""
    mark = {'path': '/', 'secure': request.is_secure, 'httponly': True, 'samesite': 'Lax'}
    if request.endpoint == 'auth.logout' and response.status_code == 302:
        response.set_cookie(ASK_ACCOUNT_COOKIE, '1', max_age=ASK_ACCOUNT_SECONDS, **mark)
        onward = os.environ.get(SIGN_OUT_SETTING, '').strip()
        if is_safe_url(onward):
            response.headers['Location'] = onward
    elif request.endpoint in SIGN_IN_ENDPOINTS and current_user.is_authenticated:
        if ASK_ACCOUNT_COOKIE in request.cookies:
            response.delete_cookie(ASK_ACCOUNT_COOKIE, **mark)
    elif request.endpoint == 'auth.sso_callback':
        # Refused: without the question the provider would offer the same account again.
        response.set_cookie(ASK_ACCOUNT_COOKIE, '1', max_age=ASK_ACCOUNT_SECONDS, **mark)
    return response


def authorize_params():
    """What the request to the provider says besides Speakr's own part."""
    if urlsplit(get_sso_config()['discovery_url'] or '').hostname != MICROSOFT_HOST:
        return {}
    if ASK_ACCOUNT_COOKIE in request.cookies:
        return {'prompt': 'select_account'}
    email = request.headers.get('Remote-Email', '').strip()
    return {'login_hint': email} if _EMAIL_RE.fullmatch(email) else {}


def register(blueprint):
    blueprint.before_app_request(go_on_to_the_provider)
    blueprint.after_app_request(mark_the_sign_out)
