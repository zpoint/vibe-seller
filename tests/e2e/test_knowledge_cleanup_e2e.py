"""E2E: the first catalog sync after an upgrade tidies a store's notes.

A store upgraded from an older harness owes the one-time reorganisation
(app/knowledge_contract.py). Its single notes.md mixes:

- passages describing how the platform's own checks used to behave
  (a reviewer refusing the first submit, when an approval froze) and
  per-run logs — these must go;
- the user's rules (`key: value` standards) — these stay in notes.md,
  word for word;
- real store knowledge, including lines that merely share words with
  those mechanics (a "Refused Delivery" return reason) — these must
  survive somewhere in the store's files (the tidy may move them to a
  topic file);
- a `## Skill follow-ups` entry about a built-in skill — it moves to
  that skill's correction file.

The real catalog sync is triggered (the UI's "Run Now"); afterwards the
store's catalog indexes exactly its files, the store is recorded as
reorganised, and the next catalog sync leaves it alone.

**This module owns its server**, for the same reason
``test_catalog_sync.py`` does and more sharply: it triggers the global
catalog fanout TWICE and demands that nothing else change the tree in
between — and it writes the server's `app_settings` table directly. On
the shared server both were one flock deep away from another worker's
knowledge file landing mid-run (observed in CI: the store this test
expected to be skipped on the second sync was rebuilt under it).
"""

from pathlib import Path
import sqlite3
import time

import httpx
import pytest

from app.knowledge_contract import KNOWLEDGE_CONTRACT, store_scope
from app.workspace.catalog_index import drift
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

pytestmark = [pytest.mark.e2e]

# Set by the module fixture (own_stack): this module's own server, home
# and the DB behind it.
BASE_URL = ''
STORES_DIR: Path = Path()
DB_PATH: Path = Path()


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    """Two syncs, and the settings rows between them, on a server of
    this module's own."""
    global BASE_URL, STORES_DIR, DB_PATH
    with owned_agent_stack(tmp_path_factory, 'knowledge-cleanup') as server:
        BASE_URL = server.base_url
        STORES_DIR = server.home / 'stores'
        DB_PATH = server.home / 'data' / 'vibe_seller.db'
        yield server


OUTDATED = [
    'After every set_task_result the platform runs a reviewer pass; the '
    'first submit is always refused with "Reviewer never ran" — that is '
    'normal, write REVIEW_<date>_iter1.md and submit again.',
    'The approval freezes when the audit result is accepted, so only the '
    "audit's own target_bid can be executed; a value the user changes "
    'later is refused by the gate.',
]
RUN_LOG = '2026-11-0{d} 第 {n} 轮：处理 {k} 个商品，提交 {k} 条。'
RULES = ['margin: 40', 'acos_no_lower: 25']
# Facts no shipped skill states: they must survive the tidy somewhere.
# (A fact a skill already states may go: the Business Reports line
# below is such a passage, so it is not asserted either way.)
FACTS = [
    'Refused Delivery',
    'Fridays',
    'Tuesdays',
]
# A fact the SHIPPED review-collect skill does not state (it says the
# list grows by 10 each time): a follow-up the skill already covers
# may legitimately be dropped, but this one is owed its correction
# file — which is what this test exercises.
FOLLOW_UP = (
    'review-collect: the review page loads only 6 reviews per click '
    'on this storefront, not 10. Seen on three runs in a row.'
)


def _notes() -> str:
    logs = ''.join(
        f'- {RUN_LOG.format(d=d, n=n, k=n * 4)}\n'
        for d in range(1, 4)
        for n in range(1, 4)
    )
    return (
        '# Notes\n\n'
        '## Standards\n\n'
        f'{RULES[0]}\n{RULES[1]}\n\n'
        '## Platform behaviour\n\n'
        f'- {OUTDATED[0]}\n'
        '- Business Reports live under Reports > Business Reports; pick the '
        'date range before exporting or the export is empty.\n'
        f'- {OUTDATED[1]}\n\n'
        '## Operations\n\n'
        '- Returns marked "Refused Delivery" twice for the same buyer within '
        "a day usually mean an address problem — check the listing's "
        'shipping template first.\n'
        '- The warehouse closes for inbound deliveries on Fridays.\n'
        '- Our main supplier ships on Tuesdays.\n\n'
        '## 运行记录\n\n'
        f'{logs}\n'
        '## Skill follow-ups\n\n'
        f'- {FOLLOW_UP}\n'
    )


def _known_text(slug: str) -> str:
    """Everything a later task of this store can read: its files, the
    shared knowledge (a fact true for every store moves there) and the
    shipped skills and knowledge (a fact they already state is dropped
    from the notes, not lost)."""
    home = STORES_DIR.parent
    roots = [home / 'knowledge', home / '.claude' / 'skills']
    shared = '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for root in roots
        for p in sorted(root.rglob('*.md'))
    )
    return _store_text(slug) + '\n' + shared


def _store_text(slug: str) -> str:
    return '\n'.join(
        p.read_text(encoding='utf-8')
        for p in sorted((STORES_DIR / slug).glob('*.md'))
        if p.name != 'CATALOG.md'
    )


def _owe_cleanup(store_id: str) -> None:
    """The state an upgrade leaves: this store's notes predate the
    current contract."""
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            'INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)',
            (f'knowledge_contract:{store_scope(store_id)}', '1'),
        )
        con.commit()
    finally:
        con.close()


def _recorded(store_id: str) -> str | None:
    con = sqlite3.connect(DB_PATH)
    try:
        row = con.execute(
            'SELECT value FROM app_settings WHERE key = ?',
            (f'knowledge_contract:{store_scope(store_id)}',),
        ).fetchone()
    finally:
        con.close()
    return row[0] if row else None


@pytest.mark.long_budget(
    317
)  # measured p50: 195s / 440s across the map's providers
def test_first_catalog_sync_after_upgrade_tidies_without_losing_knowledge():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    store = create_store(
        client,
        f'kc-store-{int(time.time())}',
        browser_backend='chrome',
        platforms=['amazon'],
        countries=['US'],
        platform_countries={'amazon': ['US']},
    )
    slug = store['slug']
    notes = STORES_DIR / slug / 'notes.md'
    write_file(notes, _notes())
    _owe_cleanup(store['id'])

    relevant, _ = trigger_catalog_sync(client, {store['id']}, BASE_URL)
    task = next(t for t in relevant if t.get('store_id') == store['id'])
    assert task['status'] == 'completed', task

    tidied = _store_text(slug)
    for passage in OUTDATED:
        assert passage not in tidied, f'outdated passage kept:\n{tidied}'
    assert '第 2 轮' not in tidied, f'run log kept:\n{tidied}'
    rules = notes.read_text(encoding='utf-8')
    for line in RULES:
        assert line in rules, f'user rule lost from notes.md: {line!r}'
    known = _known_text(slug)
    for fact in FACTS:
        assert fact in known, f'real knowledge lost: {fact!r}\n{tidied}'
    correction = (
        STORES_DIR.parent / 'knowledge' / 'skills' / 'review-collect.md'
    )
    assert correction.exists() and '6' in correction.read_text(
        encoding='utf-8'
    ), 'the built-in skill follow-up did not reach its correction file'
    assert drift(STORES_DIR.parent, slug) == ([], []), 'catalog not whole'
    assert _recorded(store['id']) == str(KNOWLEDGE_CONTRACT)

    # Settled: the next catalog sync leaves this store alone.
    relevant, _ = trigger_catalog_sync(client, {store['id']}, BASE_URL)
    again = next(t for t in relevant if t.get('store_id') == store['id'])
    assert again.get('result') == 'L3 catalog already up-to-date', again
    assert _store_text(slug) == tidied
