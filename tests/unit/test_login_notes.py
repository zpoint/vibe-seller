"""The sign-in guidance a store task starts with.

One general rule reaches every task; a browser that behaves differently
adds its own lines through its vendor spec, and no other store sees them.
"""

from pathlib import Path

import pytest

from app.browser.vendors import registered_vendor_specs
from app.models.store import Store
from app.prompts import BROWSER_FAILURE_RULES_PROMPT
from app.task_runner_context import build_store_context

pytestmark = pytest.mark.unit

_APP = Path(__file__).resolve().parents[2] / 'app'


def _context(backend: str) -> str:
    return build_store_context(
        Store(
            id='store-1',
            name='Alpha',
            slug='alpha',
            browser_backend=backend,
            browser_config='{}',
            platforms='["amazon"]',
            countries='["US"]',
            browser_oauth=None,
        )
    )


def test_a_store_gets_its_own_browsers_notes_and_no_others():
    specs = registered_vendor_specs()
    notes = {k: s.login_notes for k, s in specs.items() if s.login_notes}
    assert {'bitbrowser', 'feikua'} <= set(notes)
    for backend in specs:
        text = _context(backend)
        found = {k for k, note in notes.items() if note in text}
        assert found == ({backend} & set(notes)), backend


def test_cookie_sync_is_offered_only_where_the_browser_has_it():
    for backend, spec in registered_vendor_specs().items():
        said = 'sync the cookies' in _context(backend)
        assert said == (spec.kind != 'plain'), backend


def test_the_rule_runs_a_script_that_ships():
    path = 'browser-harness/scripts/bh_signin.py'
    skill = _APP / 'skills_v2/browser-harness/SKILL.md'
    assert '## Signing in\n' in skill.read_text('utf-8')
    assert f'.claude/skills/{path}' in skill.read_text('utf-8')
    assert '"Signing in"' in BROWSER_FAILURE_RULES_PROMPT
    manifest = (_APP / 'skills_v2/MANIFEST.txt').read_text('utf-8')
    assert path in manifest.splitlines()
    assert (_APP / 'skills_v2' / path).is_file()
