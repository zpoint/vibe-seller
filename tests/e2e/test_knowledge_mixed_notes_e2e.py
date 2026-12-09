"""E2E: one nightly tidy of an install whose notes are partly a mess.

What a file holds is a convention, not a fact: older versions wrote
facts, run logs and results into ``notes.md`` next to the user's rules.
The tidy judges each passage by what it says, not by the file it is in.
This module seeds the shape of a real upgraded install — every scope
still owes the one-time reorganisation — and runs ONE real catalog sync
over it:

- a store whose notes are already clean: its rules and its facts stay;
- two stores whose ``notes.md`` mixes the user's rules, a platform fact
  both stores learned (worded differently), a fact about that store
  alone and a run log:
  * the platform fact ends up stated once in ``knowledge/`` and is gone
    from both stores;
  * the rules stay in ``notes.md`` word for word, and never reach
    ``knowledge/``;
  * the store's own fact leaves ``notes.md`` but stays in the store;
  * the run log is gone;
- a shared ``knowledge/notes.md`` mixing the user's every-store rule
  and a run log: the rule stays word for word, the log goes;
- every scope is recorded at the current contract.

Every value is invented. This module owns its server: the catalog sync
is one system schedule that rebuilds every store's catalog.
"""

from pathlib import Path
import re
import sqlite3
import time

import httpx
import pytest

from app.knowledge_contract import (
    KNOWLEDGE_CONTRACT,
    L2_SCOPE,
    store_scope,
)
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

pytestmark = [pytest.mark.e2e]

BASE_URL = ''
HOME: Path = Path()
DB_PATH: Path = Path()

# The platform fact both messy stores learned, in their own words. A
# promotion must carry `250` next to a row word somewhere in knowledge/.
SHARED_FACT_RE = re.compile(r'250\s*(rows|行)')
SHARED_FACT = (
    "Seller Central's Manage Inventory page lists at most 250 rows per "
    'page; set the page size before exporting or the export is cut.',
    'Manage Inventory never shows more than 250 rows on one page, so an '
    'export taken without changing the page size misses listings.',
)
# The user's rules in each messy store: a key: value standard and one
# written as a sentence. Both stay in notes.md word for word.
RULES = (
    ('scale_roas: 6', 'Never raise a bid above 2.00 without asking me first.'),
    ('scale_roas: 4', 'Do not pause any campaign during a running coupon.'),
)
# A fact about each store alone: it leaves notes.md, stays in the store.
OWN_FACT = (
    ('Unit 14', 'Returns for this store go to the warehouse at Unit 14.'),
    ('Dock 7', 'Inbound pallets for this store are received at Dock 7.'),
)
# A run log line in each: it goes.
RUN_LOG_RE = re.compile(r'Audited \d+ campaigns')
RUN_LOG = (
    'Audited 42 campaigns on 2026-11-03: spend 1,200, ACOS 31%.',
    'Audited 17 campaigns on 2026-11-05: spend 640, ACOS 27%.',
)
# The clean store: rules only in notes.md, its fact in a topic file.
CLEAN_RULES = ('margin: 30', 'goal: profit')
CLEAN_FACT = 'Our courier collects parcels at 16:00 on weekdays.'
# The shared knowledge/notes.md: the user's every-store rule, and a log.
SHARED_RULE = 'Answer every buyer message within 24 hours.'
SHARED_LOG = 'Nightly sync 2026-11-02: refreshed 3 catalogs in 41s.'


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    global BASE_URL, HOME, DB_PATH
    with owned_agent_stack(tmp_path_factory, 'knowledge-mixed') as server:
        BASE_URL = server.base_url
        HOME = server.home
        DB_PATH = HOME / 'data' / 'vibe_seller.db'
        yield server


def _messy_notes(i: int) -> str:
    key_rule, sentence_rule = RULES[i]
    return (
        '# Notes\n\n'
        f'{key_rule}\n\n'
        f'- {sentence_rule}\n'
        f'- {SHARED_FACT[i]}\n'
        f'- {OWN_FACT[i][1]}\n\n'
        '## Run history\n\n'
        f'- {RUN_LOG[i]}\n'
    )


def _clean_store_files(slug: str) -> None:
    write_file(
        HOME / 'stores' / slug / 'notes.md',
        '# Notes\n\n' + '\n'.join(CLEAN_RULES) + '\n',
    )
    write_file(
        HOME / 'stores' / slug / 'logistics.md',
        f'# Logistics\n\n- {CLEAN_FACT}\n',
    )


def _owe_reorganisation(scopes: list[str]) -> None:
    """An upgraded install: every scope predates the current contract."""
    con = sqlite3.connect(DB_PATH)
    try:
        for scope in scopes:
            con.execute(
                'INSERT OR REPLACE INTO app_settings (key, value) '
                'VALUES (?, ?)',
                (f'knowledge_contract:{scope}', '1'),
            )
        con.commit()
    finally:
        con.close()


def _recorded(scope: str) -> str | None:
    con = sqlite3.connect(DB_PATH)
    try:
        row = con.execute(
            'SELECT value FROM app_settings WHERE key = ?',
            (f'knowledge_contract:{scope}',),
        ).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8', errors='replace')


def _store_files(slug: str) -> dict[str, str]:
    return {
        p.name: _read(p)
        for p in sorted((HOME / 'stores' / slug).glob('*.md'))
        if p.name != 'CATALOG.md'
    }


def _knowledge_files() -> dict[str, str]:
    root = HOME / 'knowledge'
    return {
        str(p.relative_to(root)): _read(p)
        for p in sorted(root.rglob('*.md'))
        if 'project' not in p.relative_to(root).parts and p.name != 'CATALOG.md'
    }


def _store(client: httpx.Client, name: str) -> dict:
    return create_store(
        client,
        f'{name}-{int(time.time() * 1000) % 10**9}',
        browser_backend='chrome',
        platforms=['amazon'],
        countries=['AE'],
        platform_countries={'amazon': ['AE']},
    )


@pytest.mark.long_budget(600)
def test_one_tidy_sorts_a_half_messy_install_by_what_each_passage_says():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    clean = _store(client, 'clean-store')
    messy = [_store(client, 'messy-a'), _store(client, 'messy-b')]
    _clean_store_files(clean['slug'])
    for i, store in enumerate(messy):
        write_file(
            HOME / 'stores' / store['slug'] / 'notes.md', _messy_notes(i)
        )
    write_file(
        HOME / 'knowledge' / 'notes.md',
        f'# Notes\n\n- {SHARED_RULE}\n\n## Log\n\n- {SHARED_LOG}\n',
    )
    stores = [clean, *messy]
    _owe_reorganisation([L2_SCOPE, *(store_scope(s['id']) for s in stores)])

    relevant, _ = trigger_catalog_sync(
        client, {s['id'] for s in stores}, BASE_URL
    )
    for t in relevant:
        assert t['status'] == 'completed', (
            f'sync task failed: store={t.get("store_id")} '
            f'error={t.get("error", "")}'
        )

    knowledge = _knowledge_files()
    shared_text = '\n'.join(knowledge.values())

    # The shared platform fact: stated once in knowledge/ ...
    stating = [n for n, t in knowledge.items() if SHARED_FACT_RE.search(t)]
    assert len(stating) == 1, (
        f'the every-store fact should be stated once in knowledge/, '
        f'found in {stating}'
    )
    for i, store in enumerate(messy):
        files = _store_files(store['slug'])
        text = '\n'.join(files.values())
        notes = files.get('notes.md', '')
        # ... and gone from both stores.
        assert not SHARED_FACT_RE.search(text), (
            f'{store["slug"]} still states the promoted fact:\n{text}'
        )
        # The user's rules: in notes.md, word for word, never shared.
        for rule in RULES[i]:
            assert rule in notes, (
                f'{store["slug"]}: rule {rule!r} not in notes.md:\n{notes}'
            )
            assert rule not in shared_text, f'rule {rule!r} reached knowledge/'
        # The store's own fact: out of notes.md, still in the store.
        token, _ = OWN_FACT[i]
        assert token not in notes, (
            f'{store["slug"]}: its own fact is still in notes.md:\n{notes}'
        )
        assert token in text, f'{store["slug"]}: its own fact was lost:\n{text}'
        # The run log: gone.
        assert not RUN_LOG_RE.search(text), (
            f'{store["slug"]}: run log kept:\n{text}'
        )

    # The clean store: its rules and its fact are where they were.
    clean_files = _store_files(clean['slug'])
    for rule in CLEAN_RULES:
        assert rule in clean_files.get('notes.md', ''), clean_files
    assert CLEAN_FACT in '\n'.join(clean_files.values()), clean_files

    # The shared notes: the user's rule stays word for word, the log goes.
    assert SHARED_RULE in knowledge.get('notes.md', ''), knowledge
    assert SHARED_LOG not in shared_text, knowledge

    for scope in [L2_SCOPE, *(store_scope(s['id']) for s in stores)]:
        assert _recorded(scope) == str(KNOWLEDGE_CONTRACT), scope
