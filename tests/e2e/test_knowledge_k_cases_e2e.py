"""E2E: the nightly tidy's judgement calls, on real models.

Two small synthetic stores (placeholder data only — ``acme`` brands,
invented facts, round numbers; nothing from any real workspace) pin
the tidy behaviours the other knowledge e2e tests do not already
cover — ``test_knowledge_cleanup_e2e.py`` owns run logs, app-check
notes and the skill follow-up; ``test_knowledge_promotion_e2e.py``
owns cross-store promotion and the quiet night:

- a contradiction keeps the newer fact, never the stale one alone;
- rules the user scattered among prose are gathered into notes.md,
  verbatim;
- a lesson the user taught stays in the store's own files;
- many tiny files carrying the same facts are merged, and the facts
  survive somewhere a later task reads (the store's files,
  ``knowledge/``, or a shipped skill);
- the system files are never deleted.

Each assertion is written to the DESIGN, not to one model's output:
what is asserted is that facts survive somewhere readable, never that
a passage or file shape survives byte for byte. Kept deliberately
light — one sync over two stores — so a flash model runs it in
minutes; the full messy-store matrix stays a local pre-release check.

**This module owns its server** (``test_catalog_sync.py`` explains
why): it drives the ONE system schedule whose fanout rebuilds every
store's catalog.
"""

from pathlib import Path
import re
import time

import httpx
import pytest

from app.workspace.catalog_index import drift
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

pytestmark = [pytest.mark.e2e]

# Set by the module fixture (own_stack).
BASE_URL = ''
HOME: Path = Path()
STORES_DIR: Path = Path()

# Store 1 — judgement calls in one messy notes.md.
MIX_NOTES = (
    '# Notes\n\n'
    'The storefront was migrated in March.\n\n'
    'margin_floor: 11\n\n'
    'The old payout report sat under Money > Payouts.\n\n'
    '用户要求：提报邮件只发英文。\n\n'
    '## Payout report (after the March update)\n\n'
    'The payout report moved to Money > Statements > Payouts; the old '
    'page no longer exists.\n\n'
    'bid_cap: 0.9\n\n'
    'The user rejected raising the daily ad cap to 90 — the daily cap '
    'stays at 45.\n'
)
MIX_RULES = ['margin_floor: 11', 'bid_cap: 0.9', '提报邮件只发英文']
OLD_PATH = 'Money > Payouts'
NEW_PATH = 'Statements > Payouts'
USER_LESSON = re.compile(r'daily cap\s+stays at 45|45.*daily cap|上限.*45')

# Store 2 — the same two facts in many tiny files: merged, not lost.
TINY_FACTS = (
    'The acme warehouse receives inbound pallets until 16:40.',
    'Bulky goods need a forklift booking.',
)
TINY_FILES = {
    f'note-{i:02d}.md': (
        f'# Note {i}\n\n{TINY_FACTS[0]}\n'
        + (f'{TINY_FACTS[1]}\n' if i % 2 else '')
    )
    for i in range(6)
}


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    """One fanout over both case stores, on a server of this module's."""
    global BASE_URL, HOME, STORES_DIR
    with owned_agent_stack(tmp_path_factory, 'knowledge-k-cases') as server:
        BASE_URL = server.base_url
        HOME = server.home
        STORES_DIR = HOME / 'stores'
        yield server


def _seed(client: httpx.Client) -> dict[str, dict]:
    """The two case stores, their files written, their system files
    present."""
    out = {}
    for name, files in (
        ('mix', {'notes.md': MIX_NOTES}),
        ('tiny', TINY_FILES),
    ):
        store = create_store(
            client,
            f'kc-{name}-{int(time.time())}',
            browser_backend='chrome',
            platforms=['amazon'],
            countries=['US'],
            platform_countries={'amazon': ['US']},
        )
        d = STORES_DIR / store['slug']
        for fname, content in files.items():
            write_file(d / fname, content)
        # System files the tidy must never delete.
        write_file(d / 'STORE.md', f'# Store\n\nThe {name} case store.\n')
        write_file(d / 'logistics.md', '# Logistics\n\nShips daily.\n')
        out[name] = store
    return out


def _store_text(slug: str) -> str:
    """Every knowledge file of the store, nested ones included: the
    catalog sync files a fact under ``amazon/<country>/`` as readily as
    at the top (``app/prompts/__init__.py``)."""
    return '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for p in sorted((STORES_DIR / slug).rglob('*.md'))
        if p.name != 'CATALOG.md'
    )


def _known_text(slug: str) -> str:
    """Everything a later task of this store can read: its files, the
    shared knowledge (a fact true for every store moves there) and the
    shipped skills and knowledge (a fact they already state is dropped
    from the notes, not lost)."""
    roots = [HOME / 'knowledge', HOME / '.claude' / 'skills']
    shared = '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for root in roots
        for p in sorted(root.rglob('*.md'))
        if 'project' not in p.relative_to(root).parts
    )
    return _store_text(slug) + '\n' + shared


def test_one_sync_tidies_both_case_stores_to_the_design():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    stores = _seed(client)
    by_name = {n: s['slug'] for n, s in stores.items()}

    relevant, _ = trigger_catalog_sync(
        client, {s['id'] for s in stores.values()}, BASE_URL
    )
    for t in relevant:
        assert t['status'] == 'completed', (
            f'sync task failed: store={t.get("store_id")} '
            f'error={t.get("error", "")}'
        )

    # ── The mix store: judgement calls ──
    mix = by_name['mix']
    tidied = _store_text(mix)
    notes = (STORES_DIR / mix / 'notes.md').read_text(encoding='utf-8')

    # The scattered rules are gathered into notes.md, verbatim.
    for line in MIX_RULES:
        assert line in notes, f'scattered rule lost: {line!r}'

    # The contradiction keeps the newer fact; the stale path is gone.
    assert OLD_PATH not in tidied, (
        f'the stale payout path survived:\n{tidied[:400]}'
    )
    assert NEW_PATH in _known_text(mix), 'the current payout path was lost'

    # The lesson the user taught stays in the store's own files.
    assert USER_LESSON.search(tidied), (
        'the user lesson (daily cap 45) left the store'
    )

    # ── The tiny store: duplicate merge ──
    tiny = by_name['tiny']
    for fact in TINY_FACTS:
        assert fact in _known_text(tiny), f'merged fact lost: {fact!r}'
    remaining = sorted(p.name for p in (STORES_DIR / tiny).glob('note-*.md'))
    assert len(remaining) < len(TINY_FILES), (
        f'the tiny files were not merged: {len(remaining)} remain'
    )

    # ── Both stores: system files kept, catalogs whole ──
    for name, slug in by_name.items():
        for system in ('STORE.md', 'logistics.md', 'notes.md'):
            assert (STORES_DIR / slug / system).exists(), (
                f'{name}: system file {system} deleted'
            )
        assert drift(HOME, slug) == ([], []), f'{name}: catalog not whole'
