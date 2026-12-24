"""Sharing one address with another site (STUDIO.md, "One address"): every path
this app answers at is in ROOT_PATHS (src/studio/brand.py), and the recordings
page has an address of its own that the app uses everywhere.

When a route is missing here after an upstream merge: add its first part to
ROOT_PATHS and STUDIO.md, and to the reverse proxy's rule before the release.
"""

import os
import re

import pytest

from src.app import app
from src.studio import brand
from tests.studio.support import world  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _first_part(rule):
    return rule.split('<', 1)[0]


def test_every_route_is_in_the_routing_rule():
    rule = re.compile(brand.routing_rule())
    missing = sorted({r.rule for r in app.url_map.iter_rules() if r.rule != '/' and not rule.match(_first_part(r.rule))})
    assert missing == []


def test_the_routing_rule_names_nothing_the_app_lacks():
    starts = [_first_part(r.rule) for r in app.url_map.iter_rules()]
    unused = [p for p in brand.ROOT_PATHS if not any(s == f'/{p}' or s.startswith(f'/{p}/') for s in starts)]
    assert unused == []


@pytest.mark.parametrize('path, ours', [
    ('/studio', True), ('/studio/recordings', True), ('/recordings/12', True), ('/auth/sso/callback', True),
    ('/static/js/x.js', True), ('/sw.js', True), ('/login', True),
    ('/', False), ('/auth/callback', False), ('/auth/logout', False), ('/boards/admin/', False),
    ('/administrator', False), ('/swxjs', False), ('/statistics', False)])
def test_what_the_routing_rule_matches(path, ours):
    assert bool(re.match(brand.routing_rule(), path)) is ours


def test_the_guide_has_the_routing_rule():
    # STUDIO.md is not in the image, where some of these tests run too.
    path = os.path.join(ROOT, 'STUDIO.md')
    if not os.path.isfile(path):
        pytest.skip('no STUDIO.md here')
    with open(path, encoding='utf-8') as handle:
        assert f'\n{brand.routing_rule()}\n' in handle.read()


def test_the_recordings_page_answers_at_both_addresses(world):
    client = world.client(world.user())
    for path in ('/', '/studio/recordings'):
        assert client.get(path).status_code == 200, path


def test_the_app_links_to_the_recordings_page_under_studio():
    with app.test_request_context('/'):
        from flask import url_for
        assert url_for('recordings.index') == '/studio/recordings'
        assert url_for('recordings.index', open='shares') == '/studio/recordings?open=shares'
        assert url_for('recordings.index', recording_id=7) == '/recordings/7'
        assert url_for('recordings.index', label_name='interviews') == '/label/interviews'


def test_the_recordings_page_needs_a_sign_in_at_its_new_address_too(world):
    response = world.client().get('/studio/recordings')
    assert response.status_code == 302 and '/login' in response.headers['Location']
