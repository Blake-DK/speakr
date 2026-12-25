"""What another site can do with a key: uploads into a project or none, and the one that keeps nothing."""

import json
from unittest.mock import patch

import pytest

from src.app import db
from src.models import ProcessingJob, Recording, SystemSetting
from src.studio.models import StudioUploadTranscript
from tests.studio.engine_support import Key, items, site, upload  # noqa: F401
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401
from tests.studio.test_teams_upload import SEGMENTS, _part

LOOSE = '/api/studio/recordings/loose'
UNKEPT = '/api/studio/recordings/unkept'


def test_an_upload_without_a_teams_transcript_goes_to_speech_to_text(site):  # noqa: F811
    answer = upload(site.key, f'/api/studio/projects/{site.project}/recordings', title='Weekly',
                    participants='Rowan, Kane', notes='n', meeting_date='2026-12-01T10:00:00Z')
    data = answer.get_json()
    assert answer.status_code == 202, data
    assert data['project_id'] == site.project
    row = db.session.get(Recording, data['id'])
    assert (row.user_id, row.folder_id, row.title) == (site.service, site.folder, 'Weekly')
    assert (row.participants, row.notes) == ('Rowan, Kane', 'n')
    assert row.meeting_date.isoformat() == '2026-12-01T10:00:00'
    assert db.session.get(StudioUploadTranscript, row.id) is None
    assert ProcessingJob.query.filter_by(recording_id=row.id).count() == 1


def test_an_upload_into_a_shared_project_needs_no_share_scope_and_its_people_see_it(site):  # noqa: F811
    member = site.world.user()
    site.world.share(site.owner, site.project, member)
    answer = upload(site.key, f'/api/studio/projects/{site.project}/recordings')
    assert answer.status_code == 202, answer.get_json()
    for person in (member, site.owner):
        assert answer.get_json()['id'] in items(site.world.client(person),
                                                f'/api/studio/projects/{site.project}/recordings')


def test_a_loose_upload_is_in_no_project_until_somebody_chooses_one(site):  # noqa: F811
    answer = upload(site.key, LOOSE, transcript=SEGMENTS, participants='Rowan')
    data = answer.get_json()
    assert answer.status_code == 202 and data['project_id'] is None
    row = db.session.get(Recording, data['id'])
    assert row.folder_id is None and row.participants == 'Rowan'
    assert db.session.get(StudioUploadTranscript, row.id) is not None
    loose = items(site.key, LOOSE)
    assert row.id in loose and site.recording not in loose
    assert {'is_highlighted', 'is_inbox', 'is_archived', 'status', 'error', 'duration_seconds', 'mime_type',
            'deletion_exempt', 'duplicates', 'tags'} <= set(loose[row.id])


def test_the_same_key_twice_stores_nothing_and_answers_with_the_first(site):  # noqa: F811
    first = upload(site.key, LOOSE, idempotency_key='meeting-1').get_json()
    again = upload(site.key, f'/api/studio/projects/{site.project}/recordings', idempotency_key='meeting-1',
                   content=b'\x01' * 4096)
    assert again.status_code == 200
    assert again.get_json()['id'] == first['id'] and again.get_json()['idempotent_replay'] is True
    assert Recording.query.filter_by(user_id=site.service).count() == 1


@pytest.mark.parametrize('fields, code', [
    ({'participants': 'x' * 501}, 'participants_too_long'), ({'meeting_date': 'soon'}, 'invalid_meeting_date'),
    ({'idempotency_key': 'k' * 101}, 'invalid_idempotency_key'), ({'teams_transcript': 'nope'}, 'teamsTranscript')])
def test_a_field_that_cannot_be_stored_stops_the_upload(site, fields, code):  # noqa: F811
    answer = upload(site.key, LOOSE, **fields)
    assert (answer.status_code, answer.get_json()['code']) == (400, code)
    assert Recording.query.filter_by(user_id=site.service).count() == 0


def test_no_upload_into_a_project_while_folders_are_off(site):  # noqa: F811
    SystemSetting.set_setting('enable_folders', 'false', setting_type='boolean')
    answer = upload(site.key, f'/api/studio/projects/{site.project}/recordings')
    assert (answer.status_code, answer.get_json()['code']) == (409, 'foldersOff')


@pytest.fixture
def unkept_on(monkeypatch):
    import src.api.recordings as web
    monkeypatch.setattr(web._self, 'ENABLE_INCOGNITO_MODE', True, raising=False)
    monkeypatch.setattr(web, 'ENABLE_INCOGNITO_MODE', True, raising=False)


def test_an_upload_that_keeps_nothing_answers_with_everything(site, unkept_on):  # noqa: F811
    result = {'transcription': json.dumps(SEGMENTS), 'title': 'Kick-off', 'audio_duration_seconds': 60.0}
    with patch('src.tasks.processing.transcribe_incognito', return_value=result) as transcribe, \
         patch('src.tasks.processing.generate_incognito_summary', return_value='**Short.**'), \
         patch('src.api.recordings._incognito_kept_file', side_effect=lambda path, name, form: (path, None)):
        answer = upload(site.key, UNKEPT, language='en', hotwords='Rowan', auto_summarize='true')
    data = answer.get_json()
    assert answer.status_code == 200, data
    assert (data['segments'], data['title'], data['summary']) == (SEGMENTS, 'Kick-off', '**Short.**')
    assert transcribe.call_args.kwargs['hotwords'] == 'Rowan'
    assert Recording.query.filter_by(user_id=site.service).count() == 0


def test_a_teams_transcript_alone_is_summarised_and_not_kept(site, unkept_on, caplog):  # noqa: F811
    with patch('src.tasks.processing.generate_incognito_summary', return_value='Short.'), \
         patch('src.tasks.processing._generate_incognito_title', return_value='Morning'):
        answer = site.key.post(UNKEPT, data={'teams_transcript': (_part(SEGMENTS), 't.json')},
                               content_type='multipart/form-data')
    data = answer.get_json()
    assert answer.status_code == 200, data
    assert (data['summary'], data['title'], len(data['segments'])) == ('Short.', 'Morning', 3)
    assert 'Can you hear us' not in caplog.text
    assert Recording.query.filter_by(user_id=site.service).count() == 0
    assert StudioUploadTranscript.query.count() == 0


def test_an_upload_that_keeps_nothing_is_refused_while_the_site_has_it_off(site):  # noqa: F811
    for answer in (upload(site.key, UNKEPT), upload(site.key, UNKEPT, transcript=SEGMENTS)):
        assert (answer.status_code, answer.get_json()['code']) == (403, 'incognito_disabled')
