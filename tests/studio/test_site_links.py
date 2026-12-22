"""Links from a project's page to the storyboards and tasks site (src/studio/site_links.py)."""

from src.studio.site_links import project_links
from tests.studio.support import world  # noqa: F401


def test_no_links_while_the_setting_is_off_or_not_an_address(monkeypatch):
    monkeypatch.delenv('STUDIO_SITE_URL', raising=False)
    assert project_links(2) == []
    for bad in ('javascript:alert(1)', 'https://boards.example.com/x"y', '//boards.example.com'):
        monkeypatch.setenv('STUDIO_SITE_URL', bad)
        assert project_links(2) == []


def test_the_links_name_the_project_by_its_number(monkeypatch):
    monkeypatch.setenv('STUDIO_SITE_URL', 'https://boards.example.com/')
    assert [x['url'] for x in project_links(2)] == [
        'https://boards.example.com/r/project/2/storyboards', 'https://boards.example.com/r/project/2/tasks']


def test_the_page_shows_them_only_when_set(world, monkeypatch):  # noqa: F811
    owner = world.user()
    project = world.project(owner)
    monkeypatch.delenv('STUDIO_SITE_URL', raising=False)
    assert 'data-studio-site-link' not in world.client(owner).get(f'/studio/projects/{project}').get_data(as_text=True)
    monkeypatch.setenv('STUDIO_SITE_URL', 'https://boards.example.com')
    page = world.client(owner).get(f'/studio/projects/{project}').get_data(as_text=True)
    assert f'href="https://boards.example.com/r/project/{project}/tasks"' in page
    assert '>Storyboards</a>' in page
