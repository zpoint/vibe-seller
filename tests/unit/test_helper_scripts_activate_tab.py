"""Helper scripts activate every tab they open before clicking in it.

``new_tab`` opens its tab in the background, and a background tab drops
``click_at_xy`` without an error: the call returns, the page sees nothing
(measured on a Ziniao store browser: 0 events before ``activate_tab``,
events after). A script that clicks by coordinates must therefore follow
each ``new_tab`` with ``activate_tab``.
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.unit

SKILLS = Path(__file__).resolve().parents[2] / 'app' / 'skills_v2'
_NEW_TAB = re.compile(r'^\s*(?:[\w\[\]]+\s*=\s*)?new_tab\(')
_WINDOW = 3  # lines after new_tab in which activate_tab must appear


def _clicking_scripts():
    return sorted(
        p
        for p in SKILLS.rglob('*.py')
        if 'click_at_xy(' in p.read_text(encoding='utf-8')
    )


def test_some_scripts_are_checked():
    assert _clicking_scripts(), 'no helper script calls click_at_xy'


@pytest.mark.parametrize(
    'script',
    _clicking_scripts(),
    ids=lambda p: p.relative_to(SKILLS).as_posix(),
)
def test_new_tab_is_followed_by_activate_tab(script):
    lines = script.read_text(encoding='utf-8').splitlines()
    missing = [
        n
        for n, line in enumerate(lines, 1)
        if _NEW_TAB.match(line)
        and not any('activate_tab(' in nxt for nxt in lines[n : n + _WINDOW])
    ]
    assert not missing, (
        f'{script.name}: new_tab without activate_tab on lines {missing} '
        '-- a background tab drops click_at_xy'
    )
