"""The sign-in page goes on to the provider by itself (src/studio/sign_in.py).

What these tests pin down: when it does and when the page stays, that a failed
sign-in cannot go round in circles, what the provider is asked and told, and
where a sign-out ends. Hermetic and offline: the provider is never reached.
"""

import uuid
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.integrations.flask_client import OAuth
from flask import redirect

from src.app import app, bcrypt, db
from src.auth.sso import get_sso_config
from src.models import AuditEvent, User
from src.services import audit
from src.studio import sign_in
from tests.studio.support import world  # noqa: F401

MICROSOFT = 'https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0/.well-known/openid-configuration'
OTHER = 'https://id.example.com/application/o/app/.well-known/openid-configuration'
PASSWORD = 'Sign-in-Passw0rd!'
PAGE = {'Accept': 'text/html,application/xhtml+xml'}


@pytest.fixture(autouse=True)
def sso(monkeypatch):
    """Single sign-on on, password sign-in off, as on a site that uses this."""
    for name, value in {'ENABLE_SSO': 'true', 'SSO_CLIENT_ID': 'client', 'SSO_CLIENT_SECRET': 'not-a-secret',
                        'SSO_DISCOVERY_URL': MICROSOFT, 'SSO_REDIRECT_URI': 'https://app.example.com/auth/sso/callback',
                        'SSO_DISABLE_PASSWORD_LOGIN': 'true'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(sign_in.SIGN_OUT_SETTING, raising=False)
    with app.app_context():
        audit.flush()
        before = db.session.query(db.func.max(AuditEvent.id)).scalar() or 0
    yield
    # The log keeps one failed sign-in a minute per address: one left here would swallow
    # the next test's (tests/test_audit_log_auth.py).
    with app.app_context():
        audit.flush()
        AuditEvent.query.filter(AuditEvent.id > before).delete(synchronize_session=False)
        db.session.commit()
    audit.reset_memory()


@pytest.fixture
def provider():
    """Stands in for the provider; ``provider.asked`` is what the app sent it."""
    oauth = MagicMock()
    oauth.asked = []

    def leave(**kwargs):
        oauth.asked.append(kwargs)
        return redirect('https://id.example.com/authorize')

    oauth.sso.authorize_redirect.side_effect = leave
    oauth.sso.authorize_access_token.return_value = {'access_token': 't'}
    with patch('src.api.auth.get_sso_client', return_value=oauth), \
            patch('src.api.auth.init_sso_client', return_value=oauth):
        yield oauth


def _goes_on(response):
    return response.status_code == 302 and urlsplit(response.headers['Location']).path == '/auth/sso/login'


def _next(response):
    return parse_qs(urlsplit(response.headers['Location']).query).get('next')


def _cookie(response, name):
    return [c for c in response.headers.getlist('Set-Cookie') if c.startswith(name + '=')]


def _flashes(client):
    with client.session_transaction() as session:
        return session.get('_flashes', [])


# --- when it goes on, and when the page stays --------------------------------

def test_the_sign_in_page_goes_on_to_the_provider(world):
    response = world.client().get('/login', headers=PAGE)
    assert _goes_on(response)
    assert _next(response) is None
    assert 'no-store' in response.headers['Cache-Control']


def test_a_page_that_needs_a_sign_in_leads_to_the_provider_and_back(world, provider):
    client = world.client()
    first = client.get('/account?tab=about', headers=PAGE)
    assert urlsplit(first.headers['Location']).path == '/login'
    second = client.get(first.headers['Location'], headers=PAGE)
    assert _goes_on(second)
    assert _next(second)[0].endswith('/account?tab=about')
    # "Log in to continue" has nobody to read it, now or on a later page.
    assert _flashes(client) == []
    assert client.get(second.headers['Location'], headers=PAGE).status_code == 200
    with client.session_transaction() as session:
        assert session['sso_next'].endswith('/account?tab=about')


@pytest.mark.parametrize('name, value', [
    ('ENABLE_SSO', 'false'), ('SSO_DISABLE_PASSWORD_LOGIN', 'false'), ('SSO_CLIENT_SECRET', '')])
def test_the_page_stays_when_there_is_another_way_in(world, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert world.client().get('/login', headers=PAGE).status_code == 200


@pytest.mark.parametrize('cookie', [sign_in.ASK_ACCOUNT_COOKIE, sign_in.SIGNED_OUT_COOKIE])
def test_the_page_stays_after_a_sign_out(world, cookie):
    client = world.client()
    client.set_cookie(cookie, '1')
    assert client.get('/login', headers=PAGE).status_code == 200


def test_the_page_stays_for_an_administrators_password(world):
    response = world.client().get('/login?admin=1', headers=PAGE)
    assert response.status_code == 200
    assert 'type="password"' in response.get_data(as_text=True)


def test_the_page_stays_when_there_is_a_message_to_read(world):
    client = world.client()
    with client.session_transaction() as session:
        session['_flashes'] = [('info', 'Something else happened.')]
    response = client.get('/login', headers=PAGE)
    assert response.status_code == 200
    assert 'Something else happened.' in response.get_data(as_text=True)


def test_only_a_page_load_goes_on(world):
    client = world.client()
    assert not _goes_on(client.head('/login'))
    assert not _goes_on(client.post('/login', data={'email': 'nobody@example.com', 'password': 'x'}))


def test_a_signed_in_person_is_sent_to_the_app_not_the_provider(world):
    response = world.client(world.user()).get('/login', headers=PAGE)
    assert response.status_code == 302 and not _goes_on(response)


def test_the_mark_of_a_sign_out_is_still_speakrs():
    from src.api.auth import SIGNED_OUT_COOKIE
    assert sign_in.SIGNED_OUT_COOKIE == SIGNED_OUT_COOKIE


# --- a failed sign-in does not go round in circles ----------------------------

def test_a_failed_sign_in_ends_on_the_page_with_its_message(world, provider):
    provider.sso.authorize_access_token.side_effect = RuntimeError('access_denied')
    client = world.client()
    assert _goes_on(client.get('/login', headers=PAGE))
    back = client.get('/auth/sso/callback?error=access_denied', headers=PAGE)
    assert urlsplit(back.headers['Location']).path == '/login'
    assert client.get('/login', headers=PAGE).status_code == 200
    # Reading the message uses it up; the page still waits for the person, and the
    # next try asks which account to use.
    assert _flashes(client) == []
    assert client.get('/login', headers=PAGE).status_code == 200
    client.get('/auth/sso/login', headers=dict(PAGE, **{'Remote-Email': 'someone@example.com'}))
    assert provider.asked[-1].get('prompt') == 'select_account'
    assert 'login_hint' not in provider.asked[-1]


# --- what the provider is asked -----------------------------------------------

def _asked(client, provider, **headers):
    assert client.get('/auth/sso/login', headers=dict(PAGE, **headers)).status_code == 200
    asked = dict(provider.asked[-1])
    assert asked.pop('redirect_uri') == 'https://app.example.com/auth/sso/callback'
    return asked


def test_microsoft_gets_the_proxys_address_as_a_hint(world, provider):
    assert _asked(world.client(), provider, **{'Remote-Email': ' someone@example.com '}) == {
        'login_hint': 'someone@example.com'}


@pytest.mark.parametrize('value', ['', 'someone', 'a b@example.com', '@example.com', 'x' * 65 + '@example.com'])
def test_what_is_no_address_is_no_hint(world, provider, value):
    assert _asked(world.client(), provider, **{'Remote-Email': value}) == {}


def test_after_a_sign_out_microsoft_asks_for_the_account(world, provider):
    client = world.client()
    client.set_cookie(sign_in.ASK_ACCOUNT_COOKIE, '1')
    assert _asked(client, provider, **{'Remote-Email': 'someone@example.com'}) == {'prompt': 'select_account'}


@pytest.mark.parametrize('url', [OTHER, 'https://login.microsoftonline.com.example.com/x', ''])
def test_another_provider_is_told_nothing(world, monkeypatch, url):
    monkeypatch.setenv('SSO_DISCOVERY_URL', url)
    for cookies in ({}, {'Cookie': f'{sign_in.ASK_ACCOUNT_COOKIE}=1'}):
        with app.test_request_context('/auth/sso/login', headers={'Remote-Email': 'someone@example.com', **cookies}):
            assert sign_in.authorize_params() == {}


@pytest.mark.parametrize('params', [{'login_hint': 'some+one@example.com'}, {'prompt': 'select_account'}])
def test_the_library_puts_the_parameters_in_the_address(params):
    client = OAuth(app).register(name=f'hint_{uuid.uuid4().hex[:8]}', client_id='client', client_secret='not-a-secret',
                                 authorize_url='https://id.example.com/authorize',
                                 client_kwargs={'scope': 'openid email profile'})
    with app.test_request_context('/auth/sso/login'):
        location = client.authorize_redirect(redirect_uri='https://app.example.com/cb', **params).headers['Location']
    query = parse_qs(urlsplit(location).query)
    assert {name: query[name] for name in params} == {name: [value] for name, value in params.items()}


def test_the_hint_does_not_decide_who_signs_in(world, provider):
    """The account comes from the provider's answer, whatever the header says."""
    answered, other = world.user(), world.user()
    other_email = db.session.get(User, other).email
    client = world.client()
    with patch('src.api.auth.resolve_userinfo', return_value={'sub': 'x'}), \
            patch('src.api.auth.create_or_update_sso_user', side_effect=lambda info: db.session.get(User, answered)):
        client.get('/auth/sso/callback', headers=dict(PAGE, **{'Remote-Email': other_email}))
    with client.session_transaction() as session:
        assert str(session['_user_id']).split(':')[0] == str(answered)


# --- signing out ----------------------------------------------------------------

@pytest.mark.parametrize('setting, ends_on', [
    (None, '/login'), ('', '/login'), ('/auth/logout?then=/login', '/auth/logout?then=/login'),
    ('https://elsewhere.example.com/', '/login'), ('//elsewhere.example.com', '/login')])
def test_where_a_sign_out_ends(world, monkeypatch, setting, ends_on):
    if setting is not None:
        monkeypatch.setenv(sign_in.SIGN_OUT_SETTING, setting)
    client = world.client(world.user())
    response = client.post('/logout')
    assert response.status_code == 302 and response.headers['Location'] == ends_on
    # Speakr's own mark, which clears the browser, and the add-on's.
    assert _cookie(response, sign_in.SIGNED_OUT_COOKIE)
    (mark,) = _cookie(response, sign_in.ASK_ACCOUNT_COOKIE)
    assert 'HttpOnly' in mark and 'Path=/' in mark and 'SameSite=Lax' in mark and 'Domain' not in mark
    assert client.get('/login', headers=PAGE).status_code == 200


def test_the_question_goes_once_somebody_has_signed_in(world, provider):
    user_id = world.user()
    client = world.client()
    client.set_cookie(sign_in.ASK_ACCOUNT_COOKIE, '1')
    with patch('src.api.auth.resolve_userinfo', return_value={'sub': 'x'}), \
            patch('src.api.auth.create_or_update_sso_user', side_effect=lambda info: db.session.get(User, user_id)):
        done = client.get('/auth/sso/callback', headers=PAGE)
    assert done.status_code == 302
    (gone,) = _cookie(done, sign_in.ASK_ACCOUNT_COOKIE)
    assert 'Max-Age=0' in gone or '1970' in gone
    assert client.get_cookie(sign_in.ASK_ACCOUNT_COOKIE) is None


def test_an_administrator_still_signs_in_with_a_password(world):
    admin = db.session.get(User, world.user(admin=True))
    admin.password = bcrypt.generate_password_hash(PASSWORD).decode()
    db.session.commit()
    response = world.client().post('/login?admin=1', data={'email': admin.email, 'password': PASSWORD})
    assert response.status_code == 302 and response.headers['Location'] in ('/', '/studio/recordings')


def test_the_settings_these_tests_rest_on_are_read_from_the_environment():
    assert get_sso_config()['disable_password_login'] is True
