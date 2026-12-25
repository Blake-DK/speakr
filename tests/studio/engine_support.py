"""Set-up for the tests of what another site can do with a key (tests/studio/test_engine_*.py)."""

import io
import json
import secrets
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from src.app import db
from src.models import APIToken, Recording, Speaker, User
from src.studio.models import StudioProject
from src.utils.token_auth import hash_token
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401
from tests.studio.test_teams_upload import _convert, _drop_files, _part

ALL = ('read', 'write', 'upload', 'process', 'delete')
LINES = [{'speaker': 'Rowan', 'sentence': 'Hello.', 'start_time': 1.5, 'end_time': 2.5},
         {'speaker': 'Kane', 'sentence': 'No times here.', 'start_time': None, 'end_time': None}]


class Key:
    """A client that signs every request with an API key, as another site's server does."""

    def __init__(self, world, user_id, scopes=ALL, by=None):
        plain = secrets.token_hex(16)
        db.session.add(APIToken(user_id=user_id, token_hash=hash_token(plain), name='engine',
                                scopes=json.dumps(sorted(scopes))))
        db.session.commit()
        self.client = world.client()
        self.headers = {'Authorization': f'Bearer {plain}', **({'X-Studio-By': by} if by else {})}

    def __getattr__(self, method):
        def call(url, **kwargs):
            return getattr(self.client, method)(url, headers=self.headers, **kwargs)
        return call


class Site:
    """A person's project with one recording, and the administrator account another site works with."""

    def __init__(self, world):
        self.world = world
        self.owner, self.service = world.user(), world.user(admin=True, prefix='site')
        self.project = world.project(self.owner, 'Harbour film')
        self.folder = db.session.get(StudioProject, self.project).folder_id
        self.key = Key(world, self.service, by='Ada Example')
        self.recording = world.recording(self.owner, folder_id=self.folder, title='Kick-off')

    def get(self, recording_id=None):
        db.session.expire_all()
        return db.session.get(Recording, recording_id or self.recording)


@pytest.fixture
def site(world, sharing_on, monkeypatch):  # noqa: F811
    """The site's default, which upstream's tests switch off (tests/conftest.py), and no rate limits."""
    from src.app import limiter
    monkeypatch.setenv('STUDIO_ADMINS_AS_OWNERS', 'true')
    before, limiter.enabled = limiter.enabled, False
    made = Site(world)
    monkeypatch.setenv('STUDIO_SITE_ACCOUNT', db.session.get(User, made.service).username)
    try:
        yield made
    finally:
        limiter.enabled = before
        db.session.rollback()
        _drop_files(made.service)
        for model in (APIToken, Speaker):
            model.query.filter(model.user_id.in_(world.users)).delete(synchronize_session=False)
        db.session.commit()


@contextmanager
def probed():
    with patch('src.services.recording_ingestion.get_codec_info',
               return_value={'has_video': False, 'audio_codec': 'mp3', 'duration': 60.0}), \
         patch('src.services.recording_ingestion.convert_if_needed', side_effect=_convert), \
         patch('src.services.recording_ingestion.get_duration', return_value=60.0), \
         patch('src.services.recording_ingestion.get_creation_date', return_value=None), \
         patch('src.services.webhook_dispatch.emit_webhook_event'):
        yield


def upload(key, url, transcript=None, content=b'\x00' * 2048, **fields):
    data = {'file': (io.BytesIO(b'RIFF' + content), 'Meeting.mp3'), **fields}
    if transcript is not None:
        data['teams_transcript'] = (_part(transcript), 'transcript.json')
    with probed():
        return key.post(url, data=data, content_type='multipart/form-data')


def items(key, url):
    return {i['id']: i for i in key.get(url).get_json()['items']}
