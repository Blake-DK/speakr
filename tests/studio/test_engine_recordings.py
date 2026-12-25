"""What another site can do with a key on a recording of somebody else: transcript, project, tags, marks,
notes, keeping, search, translation, voices, merge, progress; usage per month."""

import json
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from src.app import db
from src.models import InternalShare, ProcessingJob, Recording, SharedRecordingState, Speaker, Tag, User
from src.studio.models import StudioChat, StudioMessage, StudioVoiceReference
from tests.studio.engine_support import LINES, Key, items, site  # noqa: F401
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401

LOOSE = '/api/studio/recordings/loose'


# --- the transcript ---------------------------------------------------------

def test_a_transcript_is_stored_as_sent_and_summarised_only_when_asked(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/transcript'
    lines = LINES + [{'speaker': 'Room 3', 'sentence': 'x', 'start_time': 3, 'end_time': 2}]
    answer = site.key.put(url, json={'segments': lines})
    assert answer.status_code == 200, answer.get_data(as_text=True)
    data = answer.get_json()
    assert (data['segments'], data['summary_queued']) == (3, False)
    stored = json.loads(site.get().transcription)
    assert [s['speaker'] for s in stored] == ['Rowan', 'Kane', 'Room 3']
    assert (stored[1]['start_time'], stored[1]['end_time']) == (None, None)
    assert ProcessingJob.query.filter_by(recording_id=site.recording, job_type='summarize').count() == 0
    # Nobody's list of saved speakers grows.
    assert Speaker.query.filter(Speaker.user_id.in_([site.service, site.owner])).count() == 0
    # Speakr's own pages read lines without times too.
    assert site.world.client(site.owner).get(f'/api/recordings/{site.recording}').status_code == 200
    assert site.key.get(f'/api/v1/recordings/{site.recording}/transcript').status_code == 200


def test_a_summary_is_queued_when_asked_and_needs_the_process_scope(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/transcript'
    key = Key(site.world, site.service, ('write',))
    assert key.put(url, json={'segments': LINES, 'summarize': True}).status_code == 403
    assert site.get().transcription is None
    with patch('src.studio.engine.export_recording', create=True), \
         patch('src.services.reprocessing.follow_up_summary_after_edit', return_value=(True, None)) as follow:
        assert site.key.put(url, json={'segments': LINES, 'summarize': True}).get_json()['summary_queued'] is True
    assert follow.call_count == 1


def test_a_transcript_that_cannot_be_kept_changes_nothing(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/transcript'
    for body, code in (({}, 'transcript'), ({'segments': []}, 'transcript'),
                       ({'segments': [{'speaker': 'a', 'sentence': 'b', 'start_time': 'x', 'end_time': 1}]}, 'transcript'),
                       ({'segments': [dict(LINES[0], speaker='n' * 101)]}, 'speaker_name_too_long'),
                       ({'segments': LINES, 'summarize': 'yes'}, 'fieldInvalid')):
        answer = site.key.put(url, json=body)
        assert (answer.status_code, answer.get_json()['code']) == (400, code), body
    waiting = site.world.recording(site.owner, folder_id=site.folder, status='PROCESSING')
    answer = site.key.put(f'/api/studio/recordings/{waiting}/transcript', json={'segments': LINES})
    assert (answer.status_code, answer.get_json()['code']) == (400, 'transcript_not_ready_for_edit')
    assert site.get().transcription is None


# --- which project ----------------------------------------------------------

def test_a_recording_moves_to_a_shared_project_and_its_people_see_it(site):  # noqa: F811
    world = site.world  # noqa: F811
    member = world.user()
    other = world.project(site.owner, 'Second film')
    world.share(site.owner, other, member)
    url = f'/api/studio/recordings/{site.recording}/project'
    answer = site.key.put(url, json={'project_id': other})
    assert (answer.status_code, answer.get_json()['project_id']) == (200, other), answer.get_json()
    assert InternalShare.query.filter_by(recording_id=site.recording, shared_with_user_id=member).count() == 1
    assert list(items(world.client(member), f'/api/studio/projects/{other}/recordings')) == [site.recording]
    # And out again: the people of the project lose it.
    assert site.key.put(url, json={'project_id': None}).get_json()['project_id'] is None
    assert InternalShare.query.filter_by(recording_id=site.recording, shared_with_user_id=member).count() == 0
    assert site.recording in items(site.key, LOOSE)


def test_a_move_that_nobody_could_see_or_name_is_refused(site):  # noqa: F811
    private = site.world.project(site.world.user(), 'Private film')
    url = f'/api/studio/recordings/{site.recording}/project'
    answer = site.key.put(url, json={'project_id': private})
    assert (answer.status_code, answer.get_json()['code']) == (409, 'projectPrivate')
    assert site.key.put(url, json={'project_id': 999999999}).status_code == 404
    for body in ({}, {'project_id': 'x'}, {'project_id': True}):
        assert site.key.put(url, json=body).status_code == 400
    assert site.get().folder_id == site.folder


def test_a_person_moves_their_own_and_not_what_is_shared_with_them(site):  # noqa: F811
    world = site.world  # noqa: F811
    member = world.user()
    world.share(site.owner, site.project, member)
    db.session.expire_all()
    theirs = Key(world, member)
    own_project, own = world.project(member, 'Mine'), world.recording(member)
    assert theirs.put(f'/api/studio/recordings/{site.recording}/project',
                      json={'project_id': own_project}).status_code == 403
    assert theirs.put(f'/api/studio/recordings/{own}/project', json={'project_id': site.project}).status_code == 200


# --- tags -------------------------------------------------------------------

def _names(tags):
    return [t['name'] for t in tags]


def test_the_words_sent_are_the_recordings_tags_and_everybody_sees_them(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/tags'
    theirs = Tag(name='Owner word', user_id=site.owner)
    db.session.add(theirs)
    db.session.commit()
    owner = site.world.client(site.owner)
    assert owner.post(f'/api/recordings/{site.recording}/tags', json={'tag_id': theirs.id}).status_code == 200
    answer = site.key.put(url, json={'tags': ['owner WORD', ' night  shoot ', 'Budget', 'budget']})
    assert answer.status_code == 200, answer.get_json()
    assert _names(answer.get_json()['tags']) == ['Owner word', 'night shoot', 'Budget']
    assert set(answer.get_json()['tags'][0]) == {'id', 'name', 'color'}
    listed = items(site.key, f'/api/studio/projects/{site.project}/recordings')[site.recording]
    assert _names(listed['tags']) == ['Owner word', 'night shoot', 'Budget']
    detail = site.key.get(f'/api/v1/recordings/{site.recording}').get_json()
    assert detail['tags'] == answer.get_json()['tags']
    # The owner sees the words on Speakr's own page.
    page = owner.get(f'/api/recordings/{site.recording}').get_json()
    assert _names(page['tags']) == ['Owner word', 'night shoot', 'Budget']
    # Left out is taken off, the owner's own word too; a word used before is not made twice.
    assert _names(site.key.put(url, json={'tags': ['Budget']}).get_json()['tags']) == ['Budget']
    assert _names(site.key.put(url, json={'tags': ['night shoot']}).get_json()['tags']) == ['night shoot']
    assert Tag.query.filter_by(user_id=site.service).count() == 2
    assert site.key.put(url, json={'tags': []}).get_json()['tags'] == []


def test_tags_that_are_not_words_change_nothing(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/tags'
    site.key.put(url, json={'tags': ['kept']})
    for tags in (None, 'word', [1], [''], ['x' * 51], [f'w{i}' for i in range(21)]):
        answer = site.key.put(url, json={'tags': tags})
        assert (answer.status_code, answer.get_json()['code']) == (400, 'tags'), tags
    assert site.key.put(url, json={'tags': ['kept'] + [f'w{i}' for i in range(19)]}).status_code == 200


def test_a_member_tags_only_for_themselves_and_takes_nobody_elses_word_off(site):  # noqa: F811
    member = site.world.user()
    site.world.share(site.owner, site.project, member)
    url = f'/api/studio/recordings/{site.recording}/tags'
    site.key.put(url, json={'tags': ['Budget']})
    theirs = Key(site.world, member)
    answer = theirs.put(url, json={'tags': ['mine']})
    assert (answer.status_code, answer.get_json()['code']) == (403, 'personal_tag_remove_own_only')
    assert _names(theirs.put(url, json={'tags': ['Budget', 'mine']}).get_json()['tags']) == ['Budget', 'mine']
    owner = site.world.client(site.owner).get(f'/api/recordings/{site.recording}').get_json()
    assert _names(owner['tags']) == ['Budget']


# --- notes and marks --------------------------------------------------------

MARKS = {'is_inbox': False, 'is_highlighted': True, 'is_archived': True}


def _marks(data):
    return {name: data[name] for name in MARKS}


def test_the_sites_account_reads_and_writes_the_recordings_own_notes_and_marks(site):  # noqa: F811
    url = f'/api/v1/recordings/{site.recording}'
    owner = site.world.client(site.owner)
    answer = site.key.patch(url, json={'notes': 'Bring the lights.', **MARKS})
    assert answer.status_code == 200, answer.get_json()
    row = site.get()
    assert row.notes == 'Bring the lights.' and _marks(row.__dict__ | {n: getattr(row, n) for n in MARKS}) == MARKS
    assert SharedRecordingState.query.filter_by(recording_id=site.recording, user_id=site.service).count() == 0
    # The owner's own page.
    page = owner.get(f'/api/recordings/{site.recording}').get_json()
    assert page['notes'] == 'Bring the lights.' and _marks(page) == MARKS
    # And back: what the owner changes there, the key reads.
    owner.post(f'/recording/{site.recording}/toggle_highlight')
    owner.post('/save', json={'id': site.recording, 'notes': 'Bring them twice.'})
    detail = site.key.get(url).get_json()
    assert detail['notes'] == 'Bring them twice.' and detail['is_highlighted'] is False
    listed = items(site.key, f'/api/studio/projects/{site.project}/recordings')[site.recording]
    assert _marks(listed) == {**MARKS, 'is_highlighted': False}


def test_every_other_administrator_keeps_marks_of_their_own(site):  # noqa: F811
    admin = Key(site.world, site.world.user(admin=True))
    url = f'/api/v1/recordings/{site.recording}'
    assert admin.patch(url, json=MARKS).status_code == 200
    row = site.get()
    assert (bool(row.is_highlighted), bool(row.is_archived)) == (False, False)
    assert _marks(admin.get(url).get_json()) == MARKS
    assert _marks(site.key.get(url).get_json())['is_highlighted'] is False


def test_without_the_setting_the_marks_stay_the_accounts_own(site, monkeypatch):  # noqa: F811
    monkeypatch.delenv('STUDIO_SITE_ACCOUNT')
    assert site.key.patch(f'/api/v1/recordings/{site.recording}', json=MARKS).status_code == 200
    assert bool(site.get().is_highlighted) is False


# --- keeping, search, translation, voices -----------------------------------

def test_a_recording_is_kept_or_not_as_sent(site, monkeypatch):  # noqa: F811
    from src.config import startup
    url = f'/api/studio/recordings/{site.recording}/keep'
    for kept in (True, True, False):
        data = site.key.put(url, json={'keep': kept}).get_json()
        assert (data['keep'], data['auto_deletion'], data['retention_days']) == (kept, False, None)
        assert bool(site.get().deletion_exempt) is kept
    assert site.key.put(url, json={'keep': 'yes'}).status_code == 400
    monkeypatch.setattr(startup, 'ENABLE_AUTO_DELETION', True, raising=False)
    assert site.key.put(url, json={'keep': True}).get_json()['auto_deletion'] is True
    # Letting it go can delete it, so a key without that scope may only keep.
    writer = Key(site.world, site.service, ('write',))
    assert writer.put(url, json={'keep': False}).status_code == 403
    assert site.get().deletion_exempt is True


def test_search_in_everything_finds_other_peoples_recordings_for_an_administrator_only(site):  # noqa: F811
    row = site.get()
    row.transcription = json.dumps([{'speaker': 'Rowan', 'sentence': 'The zeppelin lands.', 'start_time': 1,
                                     'end_time': 2}])
    row.notes = 'Ask about the gyroscope.'
    other = site.world.recording(site.world.user())
    db.session.get(Recording, other).summary = 'A zeppelin again.'
    db.session.commit()

    def found(key, q, scope, **more):
        answer = key.get('/api/v1/search', query_string={'q': q, 'scope': scope, **more})
        assert answer.status_code == 200, answer.get_json()
        return {hit['recording_id'] for hit in answer.get_json()['results']}
    assert found(site.key, 'zeppelin', 'all') == {site.recording, other}
    assert found(site.key, 'zeppelin', 'all', recording_ids=str(site.recording)) == {site.recording}
    assert found(site.key, 'gyroscope', 'all') == {site.recording}
    assert found(site.key, 'zeppelin', 'own') == set()
    person = Key(site.world, site.world.user())
    for scope in ('own', 'shared', 'all'):
        assert found(person, 'zeppelin', scope, recording_ids=f'{site.recording},{other}') == set()
    assert found(Key(site.world, site.owner), 'zeppelin', 'all') == {site.recording}


def test_a_translation_is_speakrs_own(site):  # noqa: F811
    url = f'/api/studio/recordings/{site.recording}/translate'
    assert site.key.post(url, json={'target_language': 'Danish'}).get_json()['code'] == 'translation_no_transcription'
    row = site.get()
    row.transcription, row.transcription_requested_language = json.dumps(LINES), 'da'
    db.session.commit()
    with patch('src.services.llm.TRANSLATION_MODEL_CONFIGURED', True, create=True):
        assert site.key.post(url, json={'target_language': 'x9'}).status_code == 400
        assert site.key.post(url, json={'target_language': 'Danish'}).get_json()['same_language'] is True
        first = site.key.post(url, json={'target_language': 'German'})
        assert first.get_json()['success'] is True, first.get_json()
        job = ProcessingJob.query.filter_by(recording_id=site.recording, job_type='translate_transcription').one()
        assert (job.user_id, first.get_json()['job_id']) == (site.service, job.id)
        job.status = 'queued'
        db.session.commit()
        again = site.key.post(url, json={'target_language': 'German'}).get_json()
        assert again['already_running'] is True and again['job_id'] == job.id


def test_voices_are_compared_with_the_owners_saved_ones(site):  # noqa: F811
    def matches(vector, user_id, space_id=None, threshold=None):
        assert user_id == site.owner
        return [{'speaker_id': 5, 'name': 'Rowan', 'similarity': 91.5, 'confidence': 0.9}]
    row = site.get()
    row.speaker_embeddings = {'SPEAKER_00': [0.1, 0.2]}
    row.transcription = json.dumps([{'speaker': 'SPEAKER_00', 'sentence': 'Hi.', 'start_time': 0, 'end_time': 1}])
    db.session.commit()
    url = f'/api/studio/recordings/{site.recording}/speaker-suggestions'
    with patch('src.services.voice_profiles.find_matches', side_effect=matches):
        assert site.key.get(url).get_json() == {'SPEAKER_00': [{'name': 'Rowan', 'similarity': 91.5}]}
    member = site.world.user()
    site.world.share(site.owner, site.project, member)
    with patch('src.services.voice_profiles.find_matches', side_effect=lambda v, uid, *a: (
            [{'name': 'Leak', 'similarity': 99}] if uid != member else [])):
        assert Key(site.world, member).get(url).get_json() == {'SPEAKER_00': []}


def test_names_from_the_conversation_work_on_somebody_elses_recording(site):  # noqa: F811
    row = site.get()
    row.transcription = json.dumps([{'speaker': 'SPEAKER_00', 'sentence': 'I am Rowan.', 'start_time': 0,
                                     'end_time': 1}])
    db.session.commit()
    with patch('src.services.speaker_identification.identify_speakers_from_transcript',
               return_value={'SPEAKER_00': 'Rowan'}):
        answer = site.key.post(f'/api/v1/recordings/{site.recording}/speakers/identify')
    assert (answer.status_code, answer.get_json()['speaker_map']) == (200, {'SPEAKER_00': 'Rowan'})


def test_the_list_names_the_same_file_whoever_added_it(site):  # noqa: F811
    world = site.world  # noqa: F811
    twin = world.recording(world.user())
    for recording_id in (site.recording, twin):
        db.session.get(Recording, recording_id).file_hash = 'f' * 64
    db.session.commit()
    url = f'/api/studio/projects/{site.project}/recordings'
    assert items(site.key, url)[site.recording]['duplicates'] == [twin]
    assert items(site.key, LOOSE)[twin]['duplicates'] == [site.recording]
    # Its own people do not learn of a recording they cannot open.
    assert items(world.client(site.owner), url)[site.recording]['duplicates'] == []


def test_a_list_asks_the_database_as_often_for_ten_recordings_as_for_two(site):  # noqa: F811
    from sqlalchemy import event
    counted = []

    def count(*_):
        counted.append(1)

    def ask():
        counted.clear()
        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            assert site.key.get(LOOSE).status_code == 200
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)
        return len(counted)
    person = site.world.user()
    for n in range(2):
        site.world.recording(person)
    ask()
    two = ask()
    for n in range(8):
        made = site.world.recording(person)
        site.key.put(f'/api/studio/recordings/{made}/tags', json={'tags': ['a', 'b']})
        db.session.get(Recording, made).file_hash = 'e' * 64
    db.session.commit()
    assert ask() <= two + 3  # the tags' rows and the files' rows, each once


def test_a_projects_hints_and_language(site):  # noqa: F811
    url = f'/api/studio/projects/{site.project}'
    assert site.key.get(url).get_json()['language'] == ''
    changed = site.key.put(url, json={'hotwords': 'Rowan, Kane', 'language': 'Danish'})
    assert changed.status_code == 200, changed.get_json()
    seen = Key(site.world, site.service, ('read',)).get(url).get_json()
    assert (seen['hotwords'], seen['language']) == ('Rowan, Kane', 'da')
    assert site.key.put(url, json={'language': 'klingonish'}).get_json()['code'] == 'fieldInvalid'
    assert site.key.put(url, json={'language': 'auto'}).get_json()['language'] == ''


# --- merge ------------------------------------------------------------------

@contextmanager
def _audio_there():
    with patch('src.services.storage.service.StorageService.exists', return_value=True):
        yield


def _merge(site, **body):  # noqa: F811
    with _audio_there():
        return site.key.post('/api/studio/recordings/merge', json=body)


def _sources(recording_id):
    job = ProcessingJob.query.filter_by(recording_id=recording_id, job_type='merge').one()
    return (json.loads(job.params) if isinstance(job.params, str) else job.params)['source_ids']


def test_a_merge_of_one_persons_recordings_stays_theirs_and_in_the_project(site):  # noqa: F811
    second = site.world.recording(site.owner, folder_id=site.folder, title='Part two')
    answer = _merge(site, recording_ids=[site.recording, second], title='Whole meeting')
    data = answer.get_json()
    assert answer.status_code == 202, data
    merged = db.session.get(Recording, data['recording_id'])
    assert (merged.user_id, merged.title, merged.folder_id) == (site.owner, 'Whole meeting', site.folder)
    assert data['project_id'] == site.project
    assert _sources(merged.id) == [site.recording, second]


def test_recordings_of_several_people_in_one_project_merge_into_that_project(site):  # noqa: F811
    from src.services import recording_merge
    from src.studio import engine
    world = site.world  # noqa: F811
    member = world.user()
    world.share(site.owner, site.project, member)
    second = world.recording(member)
    assert Key(world, member).put(f'/api/studio/recordings/{second}/project',
                                  json={'project_id': site.project}).status_code == 200
    answer = _merge(site, recording_ids=[second, site.recording])
    data = answer.get_json()
    assert answer.status_code == 202 and data['project_id'] == site.project, data
    merged = db.session.get(Recording, data['recording_id'])
    assert (merged.user_id, merged.folder_id) == (site.service, site.folder)
    assert _sources(merged.id) == [second, site.recording]
    for person in (site.owner, member):
        assert merged.id in items(world.client(person), f'/api/studio/projects/{site.project}/recordings')
    # The worker checks the sources again.
    assert engine.merges(site.service, site.get(), queued=True) and not engine.merges(member, site.get(), queued=True)
    # Outside this route nothing changed: an administrator does not merge other people's recordings.
    with _audio_there(), pytest.raises(recording_merge.MergeError):
        recording_merge.create_merge_recording(db.session.get(User, site.service), [second, site.recording])


def test_a_merge_that_deletes_needs_the_delete_scope_and_strangers_do_not_merge(site):  # noqa: F811
    world = site.world  # noqa: F811
    second = world.recording(site.owner, folder_id=site.folder)
    body = {'recording_ids': [site.recording, second], 'delete_originals': True}
    assert Key(world, site.service, ('write',)).post('/api/studio/recordings/merge', json=body).status_code == 403
    somebodys = world.recording(world.user())
    answer = _merge(site, recording_ids=[site.recording, somebodys])
    assert (answer.status_code, answer.get_json()['code']) == (409, 'mergeOneProject')
    for ids in (None, [], [site.recording], ['1', '2'], [True, 2]):
        assert _merge(site, recording_ids=ids).status_code == 400
    assert ProcessingJob.query.filter_by(job_type='merge', user_id=site.owner).count() == 0


# --- progress and jobs ------------------------------------------------------

def test_progress_names_the_jobs_and_one_can_be_canceled(site):  # noqa: F811
    recording = site.world.recording(site.owner, folder_id=site.folder, status='QUEUED')
    job = ProcessingJob(user_id=site.owner, recording_id=recording, job_type='transcribe', status='queued')
    db.session.add(job)
    db.session.commit()
    job_id = job.id
    data = site.key.get(f'/api/studio/recordings/{recording}/progress').get_json()
    assert data['status'] == 'QUEUED' and data['error'] is None
    assert [(j['id'], j['type'], j['status'], j['can_cancel']) for j in data['jobs']] \
        == [(job_id, 'transcribe', 'queued', True)]
    answer = site.key.delete(f'/api/studio/jobs/{job_id}')
    assert (answer.status_code, answer.get_json()['canceled']) == (200, True)
    assert site.key.delete(f'/api/studio/jobs/{job_id}').status_code in (404, 409)


def test_an_ended_job_is_not_canceled_and_its_recording_stays(site):  # noqa: F811
    recording = site.world.recording(site.owner, status='FAILED')
    job = ProcessingJob(user_id=site.owner, recording_id=recording, job_type='transcribe', status='failed',
                        is_new_upload=True)
    db.session.add(job)
    db.session.commit()
    answer = site.key.delete(f'/api/studio/jobs/{job.id}')
    assert (answer.status_code, answer.get_json()['code']) == (409, 'job_already_finished')
    assert site.get(recording) is not None


def test_a_failed_recording_says_why_in_short(site):  # noqa: F811
    row = site.get()
    row.status, row.error_message = 'FAILED', 'No  answer\n' + 'x' * 1000
    db.session.commit()
    error = site.key.get(f'/api/studio/recordings/{site.recording}/progress').get_json()['error']
    assert error.startswith('No answer x') and len(error) == 300
    assert items(site.key, f'/api/studio/projects/{site.project}/recordings')[site.recording]['error'] == error


# --- usage and voice references ---------------------------------------------

def test_usage_counts_the_chats_answers_by_provider(site):  # noqa: F811
    chat = StudioChat(project_id=site.project, title='t')
    db.session.add(chat)
    db.session.flush()
    before = site.key.get('/api/studio/usage?months=2').get_json()['months']
    assert len(before) == 2
    count = before[-1]['chats'].get('claude', {}).get('output_tokens', 0)
    db.session.add(StudioMessage(chat_id=chat.id, role='assistant', content='a', provider='claude',
                                 usage=json.dumps({'output_tokens': 7})))
    db.session.commit()
    after = site.key.get('/api/studio/usage?months=2').get_json()['months'][-1]
    assert after['chats']['claude']['output_tokens'] == count + 7
    assert {'month', 'transcription_minutes', 'transcription_cost', 'tokens', 'token_cost'} <= set(after)


def test_a_voice_reference_can_be_changed(site):  # noqa: F811
    made = site.key.post(f'/api/studio/projects/{site.project}/voice', json={'text': 'Dry.', 'title': 'Tone'}).get_json()
    url = f'/api/studio/voice/{made["id"]}'
    assert site.key.put(url, json={'title': 'Warm', 'text': 'Warm words.'}).get_json()['text'] == 'Warm words.'
    assert site.key.put(url, json={'text': ''}).status_code == 400
    from_recording = StudioVoiceReference(project_id=site.project, title='R', recording_id=site.recording)
    db.session.add(from_recording)
    db.session.commit()
    answer = site.key.put(f'/api/studio/voice/{from_recording.id}', json={'text': 'x'})
    assert answer.get_json()['code'] == 'fromRecording'
