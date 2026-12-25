"""Running the site with a key: src/studio/manage.py."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from src.app import app, db
from src.models import APIToken, AuditEvent, ProcessingJob, Recording, SystemSetting, TokenUsage, TranscriptionUsage, User
from src.studio.models import StudioSetting
from src.utils.token_auth import hash_token
from tests.studio.engine_support import ALL, Key, site  # noqa: F401
from tests.studio.support import sharing_on, world  # noqa: F401

BASE = '/api/studio/manage/'
ROUTES = [('get', 'models'), ('put', 'models'), ('post', 'models/test'), ('get', 'usage'), ('put', 'limits/1'),
          ('get', 'jobs'), ('post', 'jobs/1/retry'), ('post', 'jobs/1/cancel'), ('post', 'jobs/clear'),
          ('get', 'deletion'), ('put', 'deletion'), ('get', 'log')]
SECRET = 'sk-test-0123456789abcdefABCDEF'
RULE = ('enable_auto_deletion', 'global_retention_days', 'deletion_mode')


@pytest.fixture
def manager(site):  # noqa: F811
    """A key of the site's account with the scope manage and no other."""
    before = {key: SystemSetting.get_setting(key, None) for key in RULE}
    rows = {row.key: row.value for row in StudioSetting.query.all()}
    yield Key(site.world, site.service, ['manage'])
    db.session.rollback()
    for key, value in before.items():
        row = SystemSetting.query.filter_by(key=key).first()
        if row is not None:
            row.value = None if value is None else str(value).lower()
    StudioSetting.query.delete()
    db.session.add_all(StudioSetting(key=key, value=value) for key, value in rows.items())
    db.session.commit()


def _ask(key, method, path):
    body = {} if method == 'get' else {'json': {}}
    return getattr(key, method)(BASE + path, **body)


def test_every_route_needs_the_scope_and_an_administrator(site, manager):  # noqa: F811
    limited, person = Key(site.world, site.service, ALL), Key(site.world, site.owner, ['manage'])
    full = Key(site.world, site.service)
    token = APIToken.query.filter_by(user_id=site.service).order_by(APIToken.id.desc()).first()
    token.scopes = None
    db.session.commit()
    listed = {(m.lower(), r.rule[len(BASE):].replace('<int:user_id>', '1').replace('<int:job_id>', '1'))
              for r in app.url_map.iter_rules() if r.rule.startswith(BASE) for m in r.methods - {'HEAD', 'OPTIONS'}}
    assert listed == set(ROUTES)
    for method, path in ROUTES:
        assert _ask(limited, method, path).status_code == 403, path
        assert _ask(full, method, path).status_code == 403, path
        assert _ask(person, method, path).status_code == 403, path
        assert getattr(site.world.client(), method)(BASE + path).status_code == 401, path


def test_the_scope_opens_nothing_else(site, manager):  # noqa: F811
    for url in ('/api/studio/projects', '/api/studio/usage', '/api/v1/recordings', '/admin/users', '/admin/settings',
                '/admin/llm-config', '/api/studio/settings', '/api/tokens'):
        assert manager.get(url).status_code == 403, url


def test_only_a_signed_in_administrator_makes_such_a_key(site, manager):  # noqa: F811
    body = {'name': 'site', 'scopes': ['manage'], 'expires_in_days': 1}
    full = Key(site.world, site.service)
    token = APIToken.query.filter_by(user_id=site.service).order_by(APIToken.id.desc()).first()
    token.scopes = None
    db.session.commit()
    assert full.post('/api/tokens', json=body).status_code == 403
    assert site.world.client(site.owner).post('/api/tokens', json=body).status_code == 403
    assert site.world.client(site.service).post('/api/tokens', json=body).status_code == 201


def _makers(monkeypatch, listed):
    monkeypatch.setenv('STUDIO_ANTHROPIC_API_KEY', SECRET)
    monkeypatch.setenv('STUDIO_OPENAI_API_KEY', SECRET)
    monkeypatch.setenv('TEXT_MODEL_BASE_URL', 'http://models.example.invalid/v1')
    monkeypatch.setenv('TEXT_MODEL_API_KEY', SECRET)
    monkeypatch.setenv('TEXT_MODEL_NAME', 'plain-model')

    class Maker:
        @staticmethod
        def list_models():
            return listed()

        @staticmethod
        def test(model):
            raise RuntimeError(f'Incorrect API key provided: {SECRET}')
    monkeypatch.setattr('src.studio.providers.module', lambda name: Maker)
    monkeypatch.setattr('src.studio.images.list_models', lambda: [{'id': 'image-9', 'label': 'image-9'}])


def test_models_are_read_and_chosen_and_no_answer_has_a_key(site, manager, monkeypatch):  # noqa: F811
    _makers(monkeypatch, lambda: [{'id': 'model-9', 'label': 'Model 9'}])
    got = manager.get(BASE + 'models')
    assert SECRET not in got.get_data(as_text=True) and 'models.example' not in got.get_data(as_text=True)
    first = got.get_json()['makers'][0]
    assert set(first) == {'id', 'label', 'enabled', 'has_key', 'model', 'default_model', 'offers'}
    assert first['offers'] == ['model-9'] and first['has_key'] is True
    assert {'use': 'summary', 'model': 'plain-model'} in got.get_json()['fixed']

    changed = manager.put(BASE + 'models', json={'makers': [{'id': first['id'], 'enabled': False, 'model': 'model-9'}],
                                                 'picture_model': 'image-9'}).get_json()
    assert (changed['makers'][0]['enabled'], changed['makers'][0]['model']) == (False, 'model-9')
    assert changed['picture'] == {'model': 'image-9', 'default_model': got.get_json()['picture']['default_model'],
                                  'has_key': True, 'offers': ['image-9']}
    back = manager.put(BASE + 'models', json={'makers': [{'id': first['id'], 'enabled': True, 'model': ''}],
                                              'picture_model': ''}).get_json()
    assert back['makers'][0]['model'] == back['makers'][0]['default_model'] == first['default_model']
    for wrong in ({'makers': [{'id': 'nobody'}]}, {'makers': 'all'}, {'picture_model': 'no spaces please'},
                  {'makers': [{'id': first['id'], 'enabled': 'yes'}]}, {'makers': [{'id': first['id'], 'model': 5}]}):
        assert manager.put(BASE + 'models', json=wrong).status_code == 400, wrong


def test_a_maker_that_does_not_answer_offers_nothing_and_its_error_names_no_key(site, manager, monkeypatch):  # noqa: F811
    def refuses():
        raise RuntimeError(f'bad key {SECRET}')
    _makers(monkeypatch, refuses)
    got = manager.get(BASE + 'models').get_json()
    assert [m['offers'] for m in got['makers']] == [[], []] and got['picture']['offers'] == ['image-9']
    tried = manager.post(BASE + 'models/test', json={'maker': got['makers'][0]['id'], 'model': 'model-9'})
    assert tried.get_json()['ok'] is False and SECRET not in tried.get_data(as_text=True)
    assert manager.post(BASE + 'models/test', json={'maker': 'nobody', 'model': ''}).status_code == 400


def test_usage_is_per_month_and_person_in_minutes(site, manager):  # noqa: F811
    today = datetime.utcnow().date()
    db.session.add(TokenUsage(user_id=site.owner, date=today, operation_type='chat', total_tokens=1200, cost=0.5))
    db.session.add(TranscriptionUsage(user_id=site.owner, date=today, connector_type='test', audio_duration_seconds=90,
                                      estimated_cost=0.25))
    db.session.commit()
    try:
        got = manager.get(BASE + 'usage?months=3').get_json()
        assert [m['month'] for m in got['months']][0] == today.strftime('%Y-%m') and len(got['months']) == 3
        mine = next(u for u in got['months'][0]['used'] if u['account_id'] == site.owner)
        assert (mine['tokens'], mine['token_cost'], mine['minutes'], mine['minute_cost']) == (1200, 0.5, 1.5, 0.25)
    finally:
        for model in (TokenUsage, TranscriptionUsage):
            model.query.filter_by(user_id=site.owner).delete()
        db.session.commit()


def test_limits_are_set_in_minutes_and_taken_away(site, manager):  # noqa: F811
    url = f'{BASE}limits/{site.owner}'
    got = manager.put(url, json={'monthly_tokens': 5000, 'monthly_minutes': 30}).get_json()
    assert (got['account_id'], got['monthly_tokens'], got['monthly_minutes']) == (site.owner, 5000, 30)
    db.session.expire_all()
    assert db.session.get(User, site.owner).monthly_transcription_budget == 1800
    assert got in manager.get(BASE + 'usage').get_json()['limits']
    for wrong in (-1, 'many', True, 2_000_000_000):
        assert manager.put(url, json={'monthly_minutes': wrong}).status_code == 400, wrong
    got = manager.put(url, json={'monthly_tokens': None, 'monthly_minutes': None}).get_json()
    assert got['monthly_tokens'] is None and got['monthly_minutes'] is None
    assert manager.put(BASE + 'limits/99999999', json={}).status_code == 404


def _job(site, status, **fields):
    job = ProcessingJob(user_id=site.owner, recording_id=site.recording, job_type='summarize', status=status,
                        params='{}', **fields)
    db.session.add(job)
    db.session.commit()
    return job.id


def test_jobs_are_listed_retried_cancelled_and_cleared_and_recordings_stay(site, manager):  # noqa: F811
    failed = _job(site, 'failed', error_message=f'Refused: api_key={SECRET}', is_new_upload=True,
                  completed_at=datetime.utcnow())
    line = next(j for j in manager.get(BASE + 'jobs').get_json()['items'] if j['id'] == failed)
    assert (line['recording_id'], line['title'], line['kind'], line['state']) == (
        site.recording, 'Kick-off', 'summarize', 'failed')
    assert line['error'] and SECRET not in line['error'] and line['since']

    assert manager.post(f'{BASE}jobs/{failed}/retry').status_code == 200
    states = {j['id']: j['state'] for j in manager.get(BASE + 'jobs').get_json()['items']}
    assert states[failed] == 'waiting'
    assert manager.post(f'{BASE}jobs/{failed}/retry').status_code == 400
    assert manager.post(f'{BASE}jobs/{failed}/cancel').status_code == 200
    assert manager.post(f'{BASE}jobs/99999999/cancel').status_code == 404

    done, failed = _job(site, 'completed'), _job(site, 'failed', is_new_upload=True)
    site.get().status = 'FAILED'
    db.session.commit()
    assert manager.post(BASE + 'jobs/clear', json={'which': 'all'}).status_code == 400
    assert manager.post(BASE + 'jobs/clear', json={'which': 'failed'}).get_json()['count'] >= 1
    left = {j['id'] for j in manager.get(BASE + 'jobs').get_json()['items']}
    assert done in left and failed not in left
    assert site.get() is not None and site.get().title == 'Kick-off'
    assert manager.post(BASE + 'jobs/clear', json={'which': 'done'}).status_code == 200


def test_titles_are_left_out_when_administrators_do_not_act_as_owners(site, manager, monkeypatch):  # noqa: F811
    job = _job(site, 'failed')
    monkeypatch.setenv('STUDIO_ADMINS_AS_OWNERS', 'false')
    assert next(j for j in manager.get(BASE + 'jobs').get_json()['items'] if j['id'] == job)['title'] == ''


def test_the_deletion_rule_is_read_and_set_and_never_runs_here(site, manager):  # noqa: F811
    old = site.get()
    old.created_at = datetime.utcnow() - timedelta(days=4000)
    db.session.commit()
    assert manager.put(BASE + 'deletion', json={'enabled': False, 'days': 0, 'mode': 'sound'}).get_json() == {
        'enabled': False, 'days': 0, 'mode': 'sound', 'due': None}
    for wrong in ({'enabled': True, 'days': 13, 'mode': 'all'}, {'enabled': True, 'days': 30, 'mode': 'some'},
                  {'enabled': 'yes', 'days': 30, 'mode': 'all'}, {'enabled': True, 'mode': 'all'},
                  {'enabled': True, 'days': True, 'mode': 'all'}):
        assert manager.put(BASE + 'deletion', json=wrong).status_code == 400, wrong
    assert manager.get(BASE + 'deletion').get_json()['enabled'] is False
    with patch('src.services.retention.process_auto_deletion') as run:
        got = manager.put(BASE + 'deletion', json={'enabled': True, 'days': 3650, 'mode': 'all'}).get_json()
        run.assert_not_called()
    assert (got['enabled'], got['days'], got['mode']) == (True, 3650, 'all')
    db.session.expire_all()
    site.get().deletion_exempt = True
    db.session.commit()
    assert manager.get(BASE + 'deletion').get_json()['due'] == got['due'] - 1
    assert site.get() is not None


def test_the_log_says_who_did_what_and_has_no_address(site, manager):  # noqa: F811
    from src.services import audit
    from tests.audit_log_support import reset_audit_settings
    reset_audit_settings()  # another file's test may have left the log switched off
    with app.test_request_context(environ_base={'REMOTE_ADDR': '203.0.113.9'}):
        audit.record('recording.deleted', recording_id=site.recording, recording_owner_id=site.owner)
    audit.flush()
    got = manager.get(BASE + 'log?limit=2')
    lines = got.get_json()['items']
    assert len(lines) == 2 and lines[0]['id'] > lines[1]['id']
    assert all(set(line) == {'id', 'at', 'who', 'what', 'on'} for line in lines)
    everything = manager.get(BASE + 'log?limit=200').get_data(as_text=True)
    assert '203.0.113.9' not in everything
    mine = next(line for line in json.loads(everything)['items'] if line['what'].startswith('recording deleted'))
    assert mine['on'] == f'Kick-off (recording {site.recording})'
    older = manager.get(f"{BASE}log?before={lines[1]['id']}").get_json()['items']
    assert all(line['id'] < lines[1]['id'] for line in older)
