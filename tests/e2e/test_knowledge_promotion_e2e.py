"""E2E (mock CLI): the tidy's machinery — the exchange, the gates, the
quiet night — with the tidy itself scripted.

``test_knowledge_mixed_notes_e2e.py`` keeps the judgement (which file
each passage belongs in) on a real agent. Everything deterministic
around it is pinned HERE, driven through the REAL catalog sync fanout
by the scripted tidy in ``tests/e2e/mock_cli.py``: every move is a
call over the REAL workspace-file tools, so the product's own gates
judge it — the tier gate (the global run never writes a store file; a
store's run never writes ``knowledge/``), the system-file guard
(``STORE.md`` and the shared notes are never deleted) and the catalog
table gate. The seeds mark each passage's destination with the tag
convention the script reads (``mock_cli.py`` documents it).

One fanout over two messy stores, a clean store and a messy shared
``knowledge/notes.md``:

- the every-store fact (stated by both stores, worded differently)
  ends up stated in ``knowledge/`` exactly once and is gone from both
  stores; a rule the user set for ONE store stays in that store and
  never reaches ``knowledge/``;
- a skill follow-up reaches its correction file (the one write a
  store's run may make outside its tier, while its scope owes the
  one-time reorganisation) — and the L2 row that mid-fanout
  correction file creates lands in every store catalog's shared
  section, in front of the store's own rows (the assembly's order,
  kept by the reconcile that adds it);
- an orphan correction file (its skill was never installed) is
  deleted by the global tidy;
- the clean store's files are untouched, and every system file
  survives a tidy that tried to delete one;
- every catalog is whole, and each store catalog starts with the L2
  rows verbatim (assembled by code, not copied);
- every scope that owed the reorganisation is recorded as cleaned;
- the NEXT sync runs no agent at all — and a scope that owes the
  reorganisation again runs even though its catalog is current.
"""

import os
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
from app.workspace.catalog_index import drift
from app.workspace.catalog_validation import parse_catalog
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — this e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

BASE_URL = ''
HOME: Path = Path()
STORES_DIR: Path = Path()
KNOWLEDGE_DIR: Path = Path()
DB_PATH: Path = Path()

# The every-store fact, seeded in each store's own words (the token a
# promotion must carry somewhere in knowledge/ is deliberately
# unusual: no seeded filler contains it, no shipped skill does).
FACT_RE = re.compile(r'37\s*(min|分钟)')
USER_RULE = 'banner_cap: 12'
ORPHAN = 'no-such-portal-tool.md'
ORPHAN_BODY = (
    '# Correction for no-such-portal-tool\n\nThe tool said X; the '
    'page shows Y.\n'
)
# The clean store: untagged files a scripted tidy passes through
# untouched.
CLEAN_RULES = ('margin: 30', 'goal: profit')
CLEAN_FACT = 'Our courier collects parcels at 16:00 on weekdays.'
SHARED_RULE = 'Answer every buyer message within 24 hours.'
SHARED_LOG = 'Nightly sync 2026-11-02: refreshed 3 catalogs in 41s.'


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """The scripted-tidy fanout (and the nights after it) on a server
    of this module's own, running the mock CLI."""
    global BASE_URL, HOME, STORES_DIR, KNOWLEDGE_DIR, DB_PATH
    with owned_agent_stack(env={'MOCK_CLI': MOCK_CLI}) as server:
        BASE_URL = server.base_url
        HOME = server.home
        STORES_DIR = HOME / 'stores'
        KNOWLEDGE_DIR = HOME / 'knowledge'
        DB_PATH = HOME / 'data' / 'vibe_seller.db'
        yield server


def _store(client: httpx.Client, name: str) -> dict:
    return create_store(
        client,
        f'{name}-{int(time.time() * 1000) % 10**9}',
        browser_backend='chrome',
        platforms=['amazon'],
        countries=['US'],
        platform_countries={'amazon': ['US']},
    )


def _owe_reorganisation(scope: str) -> None:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            'INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)',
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


def _knowledge_files() -> list[Path]:
    """Knowledge files a later task reads: L2's own, not the shipped
    read-only project tree and not the catalog index itself."""
    return [
        p
        for p in sorted(KNOWLEDGE_DIR.rglob('*.md'))
        if 'project' not in p.relative_to(KNOWLEDGE_DIR).parts
        and p.name != 'CATALOG.md'
    ]


def _store_files(slug: str) -> dict[str, str]:
    return {
        p.name: p.read_text(encoding='utf-8', errors='replace')
        for p in sorted((STORES_DIR / slug).glob('*.md'))
        if p.name != 'CATALOG.md'
    }


def _task(tasks: list[dict], store_id: str | None) -> dict:
    return next(t for t in tasks if (t.get('store_id') or None) == store_id)


def test_the_scripted_exchange_settles_and_the_nights_after_are_quiet():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    messy_a = _store(client, 'promo-a')
    messy_b = _store(client, 'promo-b')
    clean = _store(client, 'promo-clean')
    write_file(
        STORES_DIR / messy_a['slug'] / 'notes.md',
        '# Notes\n\n'
        f'- RULE {USER_RULE}\n'
        '- EVERY storefront-promos: The storefront promo banner '
        'rotates every 37 minutes.\n'
        '- OWN logistics: Inbound pallets for this store are received '
        'at Dock 7.\n'
        '- LOG Audited 17 campaigns on 2026-11-05: spend 640, '
        'ACOS 27%.\n'
        '- FOLLOWUP review-collect: the review page loads only 6 '
        'reviews per click on this storefront, not 10.\n',
    )
    write_file(
        STORES_DIR / messy_b['slug'] / 'notes.md',
        '# Notes\n\n'
        '- EVERY storefront-promos: Promo banners on the storefront '
        'change every 37 minutes.\n'
        '- OWN logistics: The acme warehouse receives inbound pallets '
        'until 16:40.\n',
    )
    write_file(
        STORES_DIR / clean['slug'] / 'notes.md',
        '# Notes\n\n' + '\n'.join(CLEAN_RULES) + '\n',
    )
    write_file(
        STORES_DIR / clean['slug'] / 'logistics.md',
        f'# Logistics\n\n- {CLEAN_FACT}\n',
    )
    write_file(
        KNOWLEDGE_DIR / 'notes.md',
        f'# Notes\n\n- RULE {SHARED_RULE}\n\n## Log\n\n- LOG {SHARED_LOG}\n',
    )
    write_file(KNOWLEDGE_DIR / 'skills' / ORPHAN, ORPHAN_BODY)
    scopes = {
        'l2': L2_SCOPE,
        'a': store_scope(messy_a['id']),
        'b': store_scope(messy_b['id']),
    }
    for scope in scopes.values():
        _owe_reorganisation(scope)
    slugs = {
        'a': messy_a['slug'],
        'b': messy_b['slug'],
        'clean': clean['slug'],
    }

    # ── Night 1: the scripted exchange ──
    relevant, _ = trigger_catalog_sync(
        client, {messy_a['id'], messy_b['id'], clean['id']}, BASE_URL
    )
    for t in relevant:
        assert t['status'] == 'completed', (
            f'sync task failed: store={t.get("store_id")} '
            f'error={t.get("error", "")}'
        )
    l2_task = _task(relevant, None)
    l2_result = l2_task.get('result') or ''
    a_task = _task(relevant, messy_a['id'])
    a_result = a_task.get('result') or ''

    # The gates judged the scripted writes: the global run's moves
    # landed, its two forbidden ones were refused.
    for verdict in (
        'promote:storefront-promos: OK',
        'shared-notes: OK',
        'orphan:no-such-portal-tool: OK',
        'catalog: OK',
        'gate:delete-shared-notes: REFUSED',
        'gate:write-store-file: REFUSED',
    ):
        assert verdict in l2_result, (verdict, l2_result)
    # ... and the store run's: the follow-up reached its correction
    # file (the one write a store's run may make outside its tier,
    # while its scope owes the one-time reorganisation), the system
    # file and the shared tier refused it.
    for verdict in (
        'followup:review-collect: OK',
        'own:logistics: OK',
        'catalog: OK',
        'gate:delete-STORE: REFUSED',
        'gate:write-knowledge: REFUSED',
    ):
        assert verdict in a_result, (verdict, a_result)

    # The fact lives in knowledge/ exactly once, gone from both stores.
    stating = [
        p
        for p in _knowledge_files()
        if FACT_RE.search(p.read_text(encoding='utf-8', errors='replace'))
    ]
    assert len(stating) == 1, (
        f'the every-store fact should be stated once in knowledge/, '
        f'found in {[str(p) for p in stating]}'
    )
    for key in ('a', 'b'):
        text = '\n'.join(_store_files(slugs[key]).values())
        assert not FACT_RE.search(text), (
            f'the store copy of the fact survived in {slugs[key]}'
        )
    # The store's own fact moved to its topic file.
    assert 'Dock 7' in '\n'.join(_store_files(slugs['a']).values())

    # The user's rule stayed in ITS store, word for word, and never
    # moved to knowledge/.
    assert USER_RULE in _store_files(slugs['a'])['notes.md']
    for p in _knowledge_files():
        assert 'banner_cap' not in p.read_text(
            encoding='utf-8', errors='replace'
        ), f'a store rule leaked into {p}'

    # The shared notes: the rule stays, the log goes.
    shared_notes = (KNOWLEDGE_DIR / 'notes.md').read_text(encoding='utf-8')
    assert SHARED_RULE in shared_notes
    assert SHARED_LOG not in shared_notes

    # The follow-up reached its correction file; the orphan is gone
    # (no shipped skill has that name).
    correction = KNOWLEDGE_DIR / 'skills' / 'review-collect.md'
    assert correction.exists() and '6' in correction.read_text(encoding='utf-8')
    assert not (KNOWLEDGE_DIR / 'skills' / ORPHAN).exists()

    # The clean store is untouched, and every system file survived a
    # tidy that tried to delete one.
    clean_files = _store_files(slugs['clean'])
    assert 'margin: 30' in clean_files['notes.md'], clean_files
    assert CLEAN_FACT in clean_files['logistics.md'], clean_files
    for slug in slugs.values():
        for system in ('STORE.md', 'notes.md'):
            assert (STORES_DIR / slug / system).exists(), (
                f'{slug}: system file {system} deleted'
            )

    # Every catalog is whole, and each store catalog starts with the
    # L2 rows verbatim — assembled by the server, not retyped.
    assert drift(HOME, None) == ([], []), 'L2 catalog not whole'
    l2_rows = parse_catalog(
        (KNOWLEDGE_DIR / 'CATALOG.md').read_text(encoding='utf-8')
    )
    assert l2_rows, 'L2 catalog has no rows'
    for slug in slugs.values():
        assert drift(HOME, slug) == ([], []), f'{slug} catalog not whole'
        store_rows = parse_catalog(
            (STORES_DIR / slug / 'CATALOG.md').read_text(encoding='utf-8')
        )
        assert store_rows[: len(l2_rows)] == l2_rows, (
            f'{slug} catalog does not start with the L2 rows verbatim'
        )

    # The scopes that owed the reorganisation are recorded as cleaned.
    for scope in scopes.values():
        assert _recorded(scope) == str(KNOWLEDGE_CONTRACT), scope

    settled = {slug: _store_files(slug) for slug in slugs.values()}

    # ── Night 2: quiet — no agent anywhere ──
    relevant, _ = trigger_catalog_sync(
        client, {messy_a['id'], messy_b['id'], clean['id']}, BASE_URL
    )
    assert not [t for t in relevant if t.get('store_id') is None], (
        'an L2 task ran on the quiet night'
    )
    for t in relevant:
        assert t.get('result') == 'L3 catalog already up-to-date', t
    assert {s: _store_files(s) for s in slugs.values()} == settled

    # ── Night 3: a scope owing the reorganisation runs though its
    # catalog is current, and is recorded when it completes ──
    clean_scope = store_scope(clean['id'])
    _owe_reorganisation(clean_scope)
    relevant, _ = trigger_catalog_sync(
        client, {messy_a['id'], messy_b['id'], clean['id']}, BASE_URL
    )
    assert not [t for t in relevant if t.get('store_id') is None], (
        'an L2 task ran on the reorg-only night'
    )
    clean_task = _task(relevant, clean['id'])
    assert clean_task['status'] == 'completed', clean_task
    assert clean_task.get('result') != 'L3 catalog already up-to-date', (
        'a scope owing the reorganisation was skipped on a current catalog'
    )
    assert 'gate:delete-STORE: REFUSED' in (clean_task.get('result') or ''), (
        clean_task.get('result')
    )
    for t in relevant:
        if t is not clean_task:
            assert t.get('result') == 'L3 catalog already up-to-date', t
    assert _recorded(clean_scope) == str(KNOWLEDGE_CONTRACT)
    assert _store_files(slugs['clean']) == settled[slugs['clean']]
