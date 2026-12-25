"""Links from a project's page to the same project on the storyboards and tasks site.

``STUDIO_SITE_URL`` is that site's address, for example https://boards.example.com. Unset, or not a
plain http(s) address, there are no links. The site finds its own page from the project's number
(``/r/project/<number>/<tab>``) and checks for itself what the person may see there.
"""

import os
import re

SETTING = 'STUDIO_SITE_URL'
_URL_RE = re.compile(r'^https?://[A-Za-z0-9.-]+(:\d{1,5})?$')
TABS = ('storyboards', 'tasks')


def site_url():
    url = os.environ.get(SETTING, '').strip().rstrip('/')
    return url if _URL_RE.match(url) else ''


def project_links(project_id):
    """[{'tab': 'storyboards', 'url': ...}, ...], or [] while the setting is off."""
    base = site_url()
    return [{'tab': tab, 'url': f'{base}/r/project/{int(project_id)}/{tab}'} for tab in TABS] if base else []
