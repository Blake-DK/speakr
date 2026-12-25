"""What the project page's template calls is there: Vue shows an empty page when one name is missing."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_page_returns_every_function_its_template_calls():
    script = (ROOT / 'static/js/studio/project.js').read_text(encoding='utf-8')
    returned = script[script.rindex('return {'):]
    returned = returned[:returned.index('};')]
    names = set(re.findall(r'[A-Za-z_]\w*', returned))
    template = (ROOT / 'templates/studio/project.html').read_text(encoding='utf-8')
    called = set()
    for value in re.findall(r'(?:\s(?:v-[\w:.-]+|[:@#][\w:.-]+))="([^"]*)"', template):
        value = re.sub(r"'[^']*'", "''", value)
        called |= set(re.findall(r'(?<![\w.$])([a-z]\w*)\(', value))
    missing = called - names - {'if', 'in', 'of', 'return', 'typeof'}
    assert not missing, missing
