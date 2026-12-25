"""Which studio routes an API key with scopes opens, and with which scope.

A route without require_scope refuses every scoped key (src/app.py,
enforce_token_scopes). The table is the whole list: a new route is closed until
it is added here and to STUDIO.md ("What another site can do with a key").
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app import app

SCOPES = {
    ('read',): {'list_projects', 'get_project', 'project_recordings', 'list_materials', 'get_material',
                'material_file', 'list_project_documents', 'get_document', 'download_document',
                'list_project_chats', 'get_chat', 'chat_config', 'project_attachables', 'list_voice', 'get_voice',
                'loose_recordings', 'recording_progress', 'recording_speaker_suggestions', 'usage'},
    ('write',): {'create_project', 'update_project', 'update_document', 'add_voice', 'update_voice',
                 'create_project_chat', 'rename_chat', 'edit_chat_message',
                 'replace_recording_transcript', 'move_recording', 'set_recording_tags', 'keep_recording',
                 'merge_recordings'},
    ('upload',): {'upload_recording_with_transcript', 'upload_loose_recording', 'upload_materials'},
    ('process',): {'stream_chat_message', 'regenerate_chat_answer', 'stop_chat_answer', 'generate_project_image',
                   'translate_recording', 'cancel_job'},
    ('upload', 'process'): {'upload_unkept'},
    # Running the site (src/studio/manage.py): a scope no key has unless its list names it.
    ('manage',): {'manage_models', 'manage_set_models', 'manage_test_model', 'manage_usage', 'manage_set_limits',
                  'manage_jobs', 'manage_retry_job', 'manage_cancel_job', 'manage_clear_jobs', 'manage_deletion',
                  'manage_set_deletion', 'manage_log'},
    ('delete',): {'delete_project', 'delete_material', 'delete_voice', 'delete_document', 'delete_chat'},
    # Typed text needs write, an answer of a chat process: the view asks (tests/studio/test_engine_papers.py).
    (): {'create_project_document'},
}


def test_each_route_asks_for_its_scope():
    for scopes, names in SCOPES.items():
        for name in names:
            assert app.view_functions[f'studio.{name}']._required_scopes == frozenset(scopes), name


def test_every_other_studio_api_route_refuses_scoped_tokens():
    listed = {f'studio.{name}' for names in SCOPES.values() for name in names} | {'studio.health'}
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith('studio.') and rule.endpoint not in listed:
            view = app.view_functions[rule.endpoint]
            assert getattr(view, '_required_scopes', None) is None, rule.rule
