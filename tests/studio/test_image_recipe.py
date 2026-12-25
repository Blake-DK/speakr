"""Dockerfile.studio keeps in step with upstream's Dockerfile. Offline: reads the two files only."""

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(name):
    path = os.path.join(ROOT, name)
    if not os.path.isfile(path):
        pytest.skip(f'no {name} here')  # inside the image
    with open(path, encoding='utf-8') as handle:
        return handle.read()


def test_the_packages_are_built_on_the_base_of_upstreams_image():
    """The files of the packages stage are copied into upstream's image, so both need one base."""
    upstream = set(re.findall(r'^FROM (python:\S+@sha256:[0-9a-f]{64})', _read('Dockerfile'), re.M))
    ours = re.findall(r'^ARG PYTHON_IMAGE=(\S+)$', _read('Dockerfile.studio'), re.M)
    assert upstream == set(ours) and len(ours) == 1


def test_nothing_is_installed_in_the_image_itself():
    """Upstream's image has no apt, pip or bash; the last stage must not need or bring them."""
    last = _read('Dockerfile.studio').split('\nFROM ')[-1]
    commands = '\n'.join(line for line in last.splitlines() if not line.startswith('#'))
    assert not re.search(r'\b(apt|apt-get|pip|bash)\b', commands)
