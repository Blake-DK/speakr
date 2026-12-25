"""Stopping an answer from another request, and the columns a database from before gets."""

from sqlalchemy import create_engine, inspect, text

from src.app import app, db
from src.studio import chats, schema
from src.studio.models import StudioChat
from tests.studio.engine_support import site  # noqa: F401
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401
from tests.studio.test_studio_chat import FakeProvider, fake  # noqa: F401


def test_stop_ends_the_answer_and_keeps_what_was_written(site, fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(chats, 'STOP_CHECK_SECONDS', 0)
    chat = site.key.post(f'/api/studio/projects/{site.project}/chats', json={'kind': 'chat'}).get_json()
    stop = f'/api/studio/chats/{chat["id"]}/stop'
    assert site.key.post(stop).get_json()['stopping'] is False

    def events(system, messages, use_web_search=False, model=None):
        yield {'type': 'text', 'text': 'First part'}
        with app.app_context():
            assert chats.request_stop(db.session.get(StudioChat, chat['id'])) is True
        yield {'type': 'text', 'text': ' never shown'}
        raise AssertionError('the model was asked for more')
    monkeypatch.setattr(fake, 'stream_chat', events)
    text_ = site.key.post(f'/api/studio/chats/{chat["id"]}/stream', json={'message': 'Hi'}).get_data(as_text=True)
    assert '"stopped": true' in text_ and 'the model was asked for more' not in text_
    rows = site.key.get(f'/api/studio/chats/{chat["id"]}').get_json()
    assert rows['messages'][-1]['content'].startswith('First part')
    assert rows['messages'][-1]['content'].endswith(chats.STOPPED_SUFFIX)
    assert rows['chat']['busy'] is False
    # The next answer is not stopped by the old request.
    monkeypatch.setattr(fake, 'stream_chat', FakeProvider().stream_chat)
    text_ = site.key.post(f'/api/studio/chats/{chat["id"]}/stream', json={'message': 'Again'}).get_data(as_text=True)
    assert '"stopped"' not in text_


def test_a_database_from_before_gets_the_new_columns():
    engine = create_engine('sqlite://')
    with engine.begin() as conn:
        for table in ('studio_message', 'studio_document', 'studio_material', 'studio_chat', 'studio_voice_reference'):
            conn.execute(text(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)'))
    schema._another_sites_people(engine)
    schema._another_sites_people(engine)
    columns = {t: {c['name'] for c in inspect(engine).get_columns(t)} for t in inspect(engine).get_table_names()}
    assert all('by_name' in names for names in columns.values())
    assert 'updated_by_name' in columns['studio_document'] and 'stop_token' in columns['studio_chat']
