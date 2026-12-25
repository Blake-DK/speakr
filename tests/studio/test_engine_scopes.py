"""What another site can do with a key: the scope of each route, whose project it reaches, and whose name is shown."""

import io

from src.app import db
from src.models import Recording, User
from src.studio.models import StudioDocument
from tests.studio.engine_support import ALL, LINES, Key, items, site, upload  # noqa: F401
from tests.studio.support import folders_on, sharing_on, world  # noqa: F401
from tests.studio.test_studio_chat import fake  # noqa: F401


def _calls(p, r):
    """(scopes, method, url, body) of the routes another site needs, one per kind for the older ones."""
    return [
        (('read',), 'get', '/api/studio/recordings/loose', None),
        (('read',), 'get', f'/api/studio/recordings/{r}/progress', None),
        (('read',), 'get', f'/api/studio/recordings/{r}/speaker-suggestions', None),
        (('read',), 'get', '/api/studio/usage', None),
        (('read',), 'get', '/api/studio/chat-config', None),
        (('write',), 'put', f'/api/studio/projects/{p}', {'logline': 'New'}),
        (('write',), 'post', f'/api/studio/projects/{p}/documents', {'title': 'Brief', 'body': 'x'}),
        (('process',), 'post', f'/api/studio/projects/{p}/documents', {'title': 'Brief', 'message_id': 999999999}),
        (('write',), 'put', f'/api/studio/recordings/{r}/transcript', {'segments': LINES}),
        (('write',), 'put', f'/api/studio/recordings/{r}/project', {'project_id': p}),
        (('write',), 'put', f'/api/studio/recordings/{r}/tags', {'tags': ['a']}),
        (('write',), 'put', f'/api/studio/recordings/{r}/keep', {'keep': True}),
        (('write',), 'post', '/api/studio/recordings/merge', {'recording_ids': [r]}),
        (('upload',), 'post', '/api/studio/recordings/loose', {}),
        (('upload',), 'post', f'/api/studio/projects/{p}/recordings', {}),
        (('process',), 'post', f'/api/studio/recordings/{r}/translate', {}),
        (('process',), 'post', '/api/studio/chats/999999999/stop', None),
        (('process',), 'delete', '/api/studio/jobs/999999999', None),
        (('delete',), 'delete', '/api/studio/materials/999999999', None),
    ]


def test_each_route_works_with_its_scope_and_is_closed_without_it(site):  # noqa: F811
    for scopes, method, url, body in _calls(site.project, site.recording):
        kwargs = {'json': body} if body is not None else {}
        for held, allowed in ((scopes, True), (tuple(s for s in ALL if s not in scopes), False)):
            answer = getattr(Key(site.world, site.service, held), method)(url, **kwargs)
            assert (answer.status_code != 403) is allowed, (held, method, url, answer.status_code)
            assert not allowed or answer.status_code < 500 or 'translate' in url, (method, url, answer.status_code)
        nobody = getattr(site.world.client(), method)(url, **kwargs)
        assert nobody.status_code in (302, 401), (method, url, nobody.status_code)


def test_an_upload_that_keeps_nothing_needs_both_scopes(site):  # noqa: F811
    for held in (('upload', 'read'), ('process', 'read')):
        answer = Key(site.world, site.service, held).post('/api/studio/recordings/unkept')
        assert answer.get_json()['code'] == 'insufficient_scope', held


def test_sharing_a_project_and_the_sites_settings_stay_closed_to_a_scoped_key(site):  # noqa: F811
    for method, url in (('get', ''), ('put', ''), ('get', '/models'), ('post', '/test')):
        assert getattr(site.key, method)(f'/api/studio/settings{url}').status_code == 403
    assert site.key.put(f'/api/studio/projects/{site.project}/people', json={'user_ids': []}).status_code == 403


def test_another_persons_key_reaches_neither_the_project_nor_its_recording(site):  # noqa: F811
    person = site.world.user()
    stranger = Key(site.world, person)
    p, r = site.project, site.recording
    mine = site.world.recording(person)
    assert upload(stranger, f'/api/studio/projects/{p}/recordings').status_code == 404
    for scopes, method, url, body in _calls(p, r):
        if str(r) in url.split('/') or str(p) in url.split('/'):
            answer = getattr(stranger, method)(url, **({'json': body} if body is not None else {}))
            assert answer.status_code == 404, (method, url, answer.status_code)
    assert stranger.put(f'/api/studio/recordings/{mine}/project', json={'project_id': p}).status_code == 404
    assert stranger.post('/api/studio/recordings/merge', json={'recording_ids': [mine, r]}).status_code == 404
    assert list(items(stranger, '/api/studio/recordings/loose')) == [mine]
    assert stranger.get('/api/studio/usage').status_code == 403
    assert db.session.get(Recording, mine).folder_id is None


def test_the_name_is_kept_beside_what_an_administrators_key_writes(site, fake):  # noqa: F811
    p = site.project
    document = site.key.post(f'/api/studio/projects/{p}/documents', json={'title': 'Brief', 'body': 'x'}).get_json()
    assert document['created_by_name'] == document['updated_by_name'] == 'Ada Example'
    voice = site.key.post(f'/api/studio/projects/{p}/voice', json={'text': 'Calm and dry.', 'title': 'Tone'}).get_json()
    assert voice['created_by_name'] == 'Ada Example'
    material = site.key.post(f'/api/studio/projects/{p}/materials', data={
        'files': (io.BytesIO(b'%PDF-1.4\n%%EOF\n'), 'deck.pdf')}, content_type='multipart/form-data').get_json()
    assert material['stored'][0]['uploaded_by_name'] == 'Ada Example', material
    chat = site.key.post(f'/api/studio/projects/{p}/chats', json={'kind': 'chat'}).get_json()
    assert chat['created_by_name'] == 'Ada Example'
    site.key.post(f'/api/studio/chats/{chat["id"]}/stream', json={'message': 'Hi'}).get_data()
    names = [m['sender_name'] for m in site.key.get(f'/api/studio/chats/{chat["id"]}').get_json()['messages']]
    assert names == ['Ada Example', None]
    # Somebody else changes the document: the maker's name stays.
    other = Key(site.world, site.service, by='%C3%98rjan%20B')
    changed = other.put(f'/api/studio/documents/{document["id"]}', json={'version': document['version'],
                                                                         'body': 'y'}).get_json()
    assert (changed['created_by_name'], changed['updated_by_name']) == ('Ada Example', 'Ørjan B')


def test_the_name_is_ignored_from_anybody_else(site):  # noqa: F811
    url = f'/api/studio/projects/{site.project}/documents'
    owners = Key(site.world, site.owner, by='Somebody Else')
    answer = owners.post(url, json={'title': 'A', 'body': 'x'}).get_json()
    assert answer['created_by_name'] == db.session.get(User, site.owner).username
    # An administrator's browser is a person, who signs with their own name.
    browser = site.world.client(site.service).post(url, headers={'X-Studio-By': 'Somebody Else'},
                                                   json={'title': 'B', 'body': 'x'}).get_json()
    assert browser['created_by_name'] == db.session.get(User, site.service).username
    assert StudioDocument.query.filter(StudioDocument.project_id == site.project,
                                       StudioDocument.by_name.isnot(None)).count() == 0


def test_a_long_or_strange_name_is_cut_and_cleaned(site):  # noqa: F811
    key = Key(site.world, site.service, by='  A%0A%00B  ' + 'x' * 300)
    name = key.post(f'/api/studio/projects/{site.project}/documents', json={'title': 'A', 'body': 'x'}).get_json()[
        'created_by_name']
    assert name.startswith('A B x') and len(name) == 100
