"""What another site can do with a key: projects, their papers and chats, and questions to the recordings.

The names of the fields are the ones another site reads (STUDIO.md, "What another site can do with a key").
"""

import io
import json
from unittest.mock import patch

import pytest

from src.app import db
from src.models import Recording, User
from src.studio.models import StudioChat, StudioMessage, StudioProject
from tests.studio.engine_support import Key, items, site  # noqa: F401
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401
from tests.studio.test_studio_chat import fake  # noqa: F401

LOOSE = '/api/studio/recordings/loose'


def _has(row, *names):
    assert set(names) <= set(row), sorted(set(names) - set(row))


# --- projects ---------------------------------------------------------------

def test_a_key_makes_a_project_and_deletes_it_only_when_it_holds_no_recording(site):  # noqa: F811
    writer = Key(site.world, site.service, ('write',))
    made = writer.post('/api/studio/projects', json={'name': 'New film'})
    assert made.status_code == 201, made.get_json()
    project = made.get_json()['id']
    _has(made.get_json(), 'id', 'name', 'logline', 'notes', 'hotwords', 'initial_prompt', 'language')
    assert writer.delete(f'/api/studio/projects/{project}').status_code == 403
    # The one of somebody else, with a recording in it.
    refused = site.key.delete(f'/api/studio/projects/{site.project}')
    assert (refused.status_code, refused.get_json()['code']) == (409, 'hasRecordings')
    assert db.session.get(StudioProject, site.project) is not None
    deleter = Key(site.world, site.service, ('delete',))
    assert deleter.delete(f'/api/studio/projects/{project}').get_json() == {'success': True}
    site.key.put(f'/api/studio/recordings/{site.recording}/project', json={'project_id': None})
    assert deleter.delete(f'/api/studio/projects/{site.project}').status_code == 200
    assert site.get() is not None


def test_a_person_still_deletes_a_project_with_recordings_on_the_page(site):  # noqa: F811
    assert site.world.client(site.owner).delete(f'/api/studio/projects/{site.project}').status_code == 200
    assert site.get() is not None


# --- papers -----------------------------------------------------------------

def test_the_papers_carry_the_fields_another_site_reads(site):  # noqa: F811
    base = f'/api/studio/projects/{site.project}'
    added = site.key.post(f'{base}/materials', data={'files': (io.BytesIO(b'%PDF-1.4\n%%EOF\n'), 'deck.pdf')},
                          content_type='multipart/form-data').get_json()
    _has(added, 'stored', 'refused')
    material = site.key.get(f'/api/studio/materials/{added["stored"][0]["id"]}').get_json()
    _has(material, 'id', 'project_id', 'name', 'kind', 'size', 'created_at', 'uploaded_by_name', 'has_text', 'text')
    _has(site.key.get(f'{base}/materials').get_json()['items'][0], 'uploaded_by_name', 'has_text')
    assert site.key.get(f'/api/studio/materials/{material["id"]}/file?download=1').data.startswith(b'%PDF')
    site.key.post(f'{base}/voice', json={'title': 'Tone', 'text': 'Dry.'})
    voice = site.key.get(f'{base}/voice').get_json()['items'][0]
    _has(voice, 'id', 'project_id', 'title', 'recording_id', 'created_at', 'chars', 'created_by_name')
    assert site.key.get(f'/api/studio/voice/{voice["id"]}').get_json()['text'] == 'Dry.'
    document = site.key.post(f'{base}/documents', json={'title': 'Brief', 'body': 'x'}).get_json()
    listed = site.key.get(f'{base}/documents').get_json()['items'][0]
    _has(listed, 'id', 'project_id', 'title', 'kind', 'kind_title', 'updated_at', 'updated_by_name', 'length', 'version')
    url = f'/api/studio/documents/{document["id"]}'
    assert site.key.put(url, json={'title': 'Brief', 'body': 'y', 'version': document['version']}).status_code == 200
    assert site.key.put(url, json={'title': 'Brief', 'body': 'z', 'version': document['version']}).status_code == 409
    assert site.key.get(f'{url}/download?format=md').status_code == 200
    _has(site.key.get(f'{base}/attachables').get_json(), 'materials', 'recordings')
    for kind, item in (('materials', material), ('voice', voice), ('documents', document)):
        assert site.key.delete(f'/api/studio/{kind}/{item["id"]}').status_code == 200


# --- chats ------------------------------------------------------------------

def _chat(site):  # noqa: F811
    return site.key.post(f'/api/studio/projects/{site.project}/chats', json={'kind': 'chat', 'provider': 'claude'}
                         ).get_json()['id']


def test_a_chat_from_its_first_message_to_a_document(site, fake):  # noqa: F811
    config = site.key.get('/api/studio/chat-config').get_json()
    _has(config, 'providers', 'workflows', 'images', 'limits')
    chat = _chat(site)
    body = {'message': 'Hi', 'provider': 'claude', 'web_search': False, 'attachments': [],
            'excluded_doc_ids': [], 'excluded_voice_ids': []}
    stream = site.key.post(f'/api/studio/chats/{chat}/stream', json=body)
    assert stream.mimetype == 'text/event-stream' and '"type": "done"' in stream.get_data(as_text=True)
    whole = site.key.get(f'/api/studio/chats/{chat}').get_json()
    _has(whole['chat'], 'id', 'project_id', 'title', 'workflow_title', 'provider', 'created_by_name', 'created_at',
         'updated_at', 'busy')
    question, answer = whole['messages']
    _has(answer, 'id', 'role', 'content', 'sender_name', 'provider', 'model', 'created_at', 'attachments', 'can_edit')
    assert (question['sender_name'], question['can_edit'], answer['can_edit']) == ('Ada Example', True, False)
    found = site.key.get(f'/api/studio/projects/{site.project}/chats?q=Hi').get_json()['items']
    assert [c['id'] for c in found] == [chat] and 'match_snippet' in found[0]
    # An answer becomes a document with the process scope, whoever's name it carries.
    url = f'/api/studio/projects/{site.project}/documents'
    assert Key(site.world, site.service, ('write',)).post(url, json={'message_id': answer['id']}).status_code == 403
    kept = Key(site.world, site.service, ('process',), by='Ada Example').post(
        url, json={'title': 'Kept', 'message_id': answer['id']})
    assert (kept.status_code, kept.get_json()['created_by_name']) == (201, 'Ada Example')
    assert Key(site.world, site.service, ('process',)).post(url, json={'title': 'T', 'body': 'x'}).status_code == 403
    # The question in other words, and the answer once more.
    assert site.key.put(f'/api/studio/messages/{question["id"]}', json={'content': 'Hello'}).status_code == 200
    again = site.key.post(f'/api/studio/chats/{chat}/regenerate', json={k: v for k, v in body.items() if k != 'message'})
    assert '"type": "done"' in again.get_data(as_text=True)
    texts = [m['content'] for m in site.key.get(f'/api/studio/chats/{chat}').get_json()['messages']]
    assert len(texts) == 2 and texts[0] == 'Hello'


def test_letting_go_of_the_stream_stops_the_model_and_keeps_the_text(site, fake, monkeypatch):  # noqa: F811
    from src.studio import chats
    closed = []

    def events(system, messages, use_web_search=False, model=None):
        try:
            yield {'type': 'text', 'text': 'First part'}
            yield {'type': 'text', 'text': ' second part'}
            raise AssertionError('the model was asked for more')
        finally:
            closed.append(True)
    monkeypatch.setattr(fake, 'stream_chat', events)
    chat = _chat(site)
    answer = site.key.post(f'/api/studio/chats/{chat}/stream', json={'message': 'Hi'}, buffered=False)
    for piece in answer.response:
        if b'First part' in (piece if isinstance(piece, bytes) else piece.encode()):
            break
    answer.close()
    assert closed == [True]
    db.session.expire_all()
    last = StudioMessage.query.filter_by(chat_id=chat).order_by(StudioMessage.id.desc()).first()
    assert last.role == 'assistant' and last.content.startswith('First part')
    assert last.content.endswith(chats.STOPPED_SUFFIX)
    assert site.key.get(f'/api/studio/chats/{chat}').get_json()['chat']['busy'] is False


def test_a_name_with_other_letters_arrives_as_written(site):  # noqa: F811
    key = Key(site.world, site.service, by='Zoë Müller-Ørsted')
    made = key.post(f'/api/studio/projects/{site.project}/documents', json={'title': 'T', 'body': 'x'}).get_json()
    assert made['created_by_name'] == 'Zoë Müller-Ørsted'


# --- questions to the recordings --------------------------------------------

@pytest.fixture
def chunks(site):  # noqa: F811
    """Two recordings of two people, cut up for the search by meaning."""
    from src.models import TranscriptChunk
    other = site.world.recording(site.world.user(), title='Elsewhere')
    for recording_id, words in ((site.recording, 'The zeppelin lands at noon.'), (other, 'A zeppelin in the rain.')):
        row = db.session.get(Recording, recording_id)
        row.transcription = json.dumps([{'speaker': 'Rowan', 'sentence': words, 'start_time': 1, 'end_time': 2}])
        db.session.add(TranscriptChunk(recording_id=recording_id, user_id=row.user_id, chunk_index=0, content=words,
                                       start_time=1.0, end_time=2.0, speaker_name='Rowan'))
    db.session.commit()
    yield {'mine': site.recording, 'other': other}
    db.session.rollback()
    TranscriptChunk.query.filter(TranscriptChunk.recording_id.in_([site.recording, other])).delete(
        synchronize_session=False)
    db.session.commit()


def _searched(user_id, ids):
    from src.services.embeddings import basic_text_search_chunks
    return {chunk.recording_id for chunk, _score in basic_text_search_chunks(
        user_id, 'zeppelin', {'recording_ids': ids} if ids else None, 10)}


def test_the_search_by_meaning_reads_what_an_administrator_names_and_nobody_elses_else(site, chunks):  # noqa: F811
    from src.services.inquire_agent import resolve_allowed_recording_ids
    both = [chunks['mine'], chunks['other']]
    assert _searched(site.service, both) == set(both)
    assert _searched(site.service, None) == set()
    assert _searched(site.owner, both) == {chunks['mine']}
    assert resolve_allowed_recording_ids(site.service, {'recording_ids': both}) == set(both)
    assert resolve_allowed_recording_ids(site.service, {}) == set()
    assert resolve_allowed_recording_ids(site.owner, {'recording_ids': both}) == {chunks['mine']}


def test_search_by_meaning_with_scope_all(site, chunks):  # noqa: F811
    from src.services import search_v1
    with patch('src.services.embeddings.EMBEDDINGS_AVAILABLE', False):
        def found(user_id, scope):
            return {hit['recording_id'] for hit in search_v1.semantic_search(
                db.session.get(User, user_id), 'zeppelin', scope=scope, recording_ids=list(chunks.values()))}
        assert found(site.service, 'all') == set(chunks.values())
        assert found(site.service, 'own') == set()
        assert found(site.owner, 'all') == {chunks['mine']}


def test_a_question_over_the_recordings_named(site, chunks, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ENABLE_INQUIRE_MODE', 'true')
    asked = []

    def stream(user, data, **_more):
        asked.append((user.id, sorted(data['filter_recording_ids'])))
        yield 'data: {"delta": "At noon."}\n\n'
    body = {'question': 'When?', 'scope': 'all', 'mode': 'auto', 'history': [],
            'filters': {'recording_ids': sorted(chunks.values())}}
    with patch('src.api.inquire.inquire_stream', stream):
        answer = site.key.post('/api/v1/inquire', json=body)
        assert answer.status_code == 200, answer.get_json()
        _has(answer.get_json(), 'answer', 'citations')
        assert asked == [(site.service, sorted(chunks.values()))]
        Key(site.world, site.owner).post('/api/v1/inquire', json=body)
        assert asked[1] == (site.owner, [chunks['mine']])
        assert Key(site.world, site.service, ('read',)).post('/api/v1/inquire', json=body).status_code == 403


def test_a_question_to_one_recording_of_somebody_else(site, chunks):  # noqa: F811
    from types import SimpleNamespace
    said = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='At noon.'))])
    url = f'/api/v1/recordings/{chunks["other"]}/chat'
    with patch('src.services.llm_config.is_configured', return_value=True), \
         patch('src.services.llm.call_chat_completion', return_value=said):
        answer = site.key.post(url, json={'message': 'When?', 'conversation_history': [], 'with_sources': True})
        assert (answer.status_code, answer.get_json()['response']) == (200, 'At noon.'), answer.get_json()
        assert Key(site.world, site.owner).post(url, json={'message': 'When?'}).status_code == 404
    assert db.session.query(StudioChat.id).filter_by(project_id=site.project).count() == 0
