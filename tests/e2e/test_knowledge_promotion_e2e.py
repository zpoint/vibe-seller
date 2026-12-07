"""E2E: the global run promotes an every-store fact; the night after is quiet.

Plan B (PR #419) made the global (L2) run the only one that sees every
store: it searches ``stores/`` and moves a fact that holds for every
store into ``knowledge/``; each store's own run then removes its copy.
This pins the whole exchange on real models, through the real catalog
sync fanout, on a server this module owns (the fanout is ONE system
schedule — see ``test_catalog_sync.py`` for why ownership is not
optional). Kept deliberately light — two stores with tiny notes, one
promoting sync and one quiet one — so a flash model runs it in
minutes: the full multi-store behaviour stays a local pre-release
check.

- the same platform fact, seeded in both stores worded differently,
  ends up stated in ``knowledge/`` exactly once and is gone from both
  stores' own files;
- a rule the user set for ONE store stays in that store, word for
  word, and never reaches ``knowledge/``;
- an orphan correction file (its skill was never installed) is
  deleted by the global tidy;
- every catalog is whole and each store catalog starts with the L2
  rows verbatim (they are assembled by code, not copied by the model);
- the NEXT sync runs no agent at all: no L2 task is created and every
  store reports its catalog already up-to-date.
"""

from pathlib import Path
import re
import time

import httpx
import pytest

from app.workspace.catalog_index import drift
from app.workspace.catalog_validation import parse_catalog
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

pytestmark = [pytest.mark.e2e]

# Set by the module fixture (own_stack): this module's own server, home
# and stores.
BASE_URL = ''
HOME: Path = Path()
KNOWLEDGE_DIR: Path = Path()
STORES_DIR: Path = Path()

# The every-store fact, seeded in each store's own words. The token a
# promotion must carry somewhere in `knowledge/` — `37` next to a
# minute word, so a reworded sentence still matches — is deliberately
# unusual: no seeded filler contains it, and no shipped skill does.
FACT_RE = re.compile(r'37\s*(min|分钟)')
FACT_WORDINGS = (
    'The storefront promo banner rotates every 37 minutes.',
    'Promo banners on the storefront change every 37 minutes.',
)
USER_RULE = 'banner_cap: 12'
ORPHAN = 'no-such-portal-tool.md'
ORPHAN_BODY = (
    '# Correction for no-such-portal-tool\n\nThe tool said X; the '
    'page shows Y.\n'
)


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    """One promoting fanout, and the quiet one after it, on a server
    of this module's own."""
    global BASE_URL, HOME, KNOWLEDGE_DIR, STORES_DIR
    with owned_agent_stack(tmp_path_factory, 'knowledge-promotion') as server:
        BASE_URL = server.base_url
        HOME = server.home
        KNOWLEDGE_DIR = HOME / 'knowledge'
        STORES_DIR = HOME / 'stores'
        yield server


def _notes(fact: str, with_rule: bool) -> str:
    rule = f'{USER_RULE}\n' if with_rule else ''
    return (
        '# Notes\n\n'
        f'{rule}'
        f'- {fact}\n'
        '- Packing slips print from the back office printer.\n'
    )


def _seed_stores(client: httpx.Client) -> list[dict]:
    """Two stores, the fact in each one's own words; the first also
    carries a rule the user set for it alone."""
    stores = []
    for i, fact in enumerate(FACT_WORDINGS):
        store = create_store(
            client,
            f'promo-store-{chr(ord("a") + i)}-{int(time.time())}',
            browser_backend='chrome',
            platforms=['amazon'],
            countries=['US'],
            platform_countries={'amazon': ['US']},
        )
        write_file(
            STORES_DIR / store['slug'] / 'notes.md',
            _notes(fact, with_rule=i == 0),
        )
        stores.append(store)
    return stores


def _store_text(slug: str) -> str:
    return '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for p in sorted((STORES_DIR / slug).glob('*.md'))
        if p.name != 'CATALOG.md'
    )


def _knowledge_files() -> list[Path]:
    """Knowledge files a later task reads: L2's own, not the shipped
    read-only project tree and not the catalog index itself."""
    return [
        p
        for p in sorted(KNOWLEDGE_DIR.rglob('*.md'))
        if 'project' not in p.relative_to(KNOWLEDGE_DIR).parts
        and p.name != 'CATALOG.md'
    ]


def test_promotion_moves_an_every_store_fact_and_the_next_night_is_quiet():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    stores = _seed_stores(client)
    write_file(KNOWLEDGE_DIR / 'skills' / ORPHAN, ORPHAN_BODY)
    slugs = [s['slug'] for s in stores]

    # ── Night 1: one fanout promotes, deletes the orphan, settles ──
    relevant, _ = trigger_catalog_sync(
        client, {s['id'] for s in stores}, BASE_URL
    )
    for t in relevant:
        assert t['status'] == 'completed', (
            f'sync task failed: store={t.get("store_id")} '
            f'error={t.get("error", "")}'
        )

    # The fact lives in knowledge/ exactly once.
    stating = [
        p
        for p in _knowledge_files()
        if FACT_RE.search(p.read_text(encoding='utf-8', errors='replace'))
    ]
    assert len(stating) == 1, (
        f'the every-store fact should be stated once in knowledge/, '
        f'found in {[str(p) for p in stating]}'
    )
    # ... and is gone from both stores' own files.
    for slug in slugs:
        assert not FACT_RE.search(_store_text(slug)), (
            f'the store copy of the fact survived in {slug}'
        )

    # The user's rule stayed in ITS store, word for word...
    assert USER_RULE in (
        STORES_DIR / slugs[0] / 'notes.md'
    ).read_text(encoding='utf-8'), 'the store rule was lost'
    # ... and never moved to knowledge/.
    for p in _knowledge_files():
        assert 'banner_cap' not in p.read_text(
            encoding='utf-8', errors='replace'
        ), f'a store rule leaked into {p}'

    # The orphan correction is gone: no shipped skill has that name.
    assert not (KNOWLEDGE_DIR / 'skills' / ORPHAN).exists(), (
        'the orphan correction file was not deleted'
    )

    # Every catalog is whole...
    assert drift(HOME, None) == ([], []), 'L2 catalog not whole'
    for slug in slugs:
        assert drift(HOME, slug) == ([], []), f'{slug} catalog not whole'

    # ...and each store catalog starts with the L2 rows verbatim —
    # assembled by the server, not retyped by the model.
    l2_rows = parse_catalog(
        (KNOWLEDGE_DIR / 'CATALOG.md').read_text(encoding='utf-8')
    )
    assert l2_rows, 'L2 catalog has no rows'
    for slug in slugs:
        store_rows = parse_catalog(
            (STORES_DIR / slug / 'CATALOG.md').read_text(encoding='utf-8')
        )
        assert store_rows[: len(l2_rows)] == l2_rows, (
            f'{slug} catalog does not start with the L2 rows verbatim'
        )

    # ── Night 2: quiet — no agent anywhere ──
    relevant, _ = trigger_catalog_sync(
        client, {s['id'] for s in stores}, BASE_URL
    )
    assert not [t for t in relevant if t.get('store_id') is None], (
        'an L2 task ran on the quiet night'
    )
    for t in relevant:
        assert t.get('result') == 'L3 catalog already up-to-date', t
