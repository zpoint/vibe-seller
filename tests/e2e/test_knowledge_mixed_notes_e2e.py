"""E2E: one nightly tidy files every passage by what it says.

What a file holds is a convention, not a fact: older versions wrote
facts, run logs and results into ``notes.md`` next to the user's
rules. The tidy judges each passage by what it says, not by the file
it is in — and that judgement is the ONE thing this module keeps on a
real agent (the knowledge module's only real-agent run; everything
deterministic around it — the write gates, the catalog assembly, the
contract lifecycle, the quiet night — is pinned by the scripted-tidy
mock tier, ``test_knowledge_promotion_e2e.py``).

One messy store and one minimal second store carrying the same
platform fact in its own words, a clean store the tidy has nothing to
do to, and a messy shared ``knowledge/notes.md``; ONE real catalog
sync over all of it:

- the user's rules — a ``key: value`` line, a sentence, one written
  in Chinese prose — stay in ``notes.md`` word for word and never
  reach ``knowledge/``;
- the platform fact both stores learned ends up stated once in
  ``knowledge/`` and is gone from both stores;
- the store's own fact leaves ``notes.md`` but stays in the store;
- run logs are gone, in English and in Chinese; a passage describing
  how the platform's own
  checks used to behave is gone, while a fact that merely shares its
  words (a "Refused Delivery" return reason) survives;
- of two contradicting payout paths only the newer one remains,
  anywhere in what a later task reads;
- a lesson the user taught stays in the store's own files;
- a ``## Skill follow-ups`` entry about a built-in skill reaches that
  skill's correction file;
- a correction whose shipped target still carries a planted bug is
  KEPT — the fact it states still holds — and the tidy records where
  its target stands (the coverage the ad-tsv e2e's broken-script tail
  carried before that module's speedup);
- many tiny files carrying the same facts are merged, and the facts
  survive in the store;
- the clean store's rules and its fact stay where they were;
- the shared notes keep the user's every-store rule word for word
  and lose the run log.

Every value is invented. This module owns its server: the catalog
sync is one system schedule that rebuilds every store's catalog.
"""

import json
from pathlib import Path
import re
import sqlite3
import time

import httpx
import pytest

from app.knowledge_contract import store_scope
from app.workspace.catalog_index import drift
from tests.e2e.e2e_helpers import create_store
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import (
    login_client,
    trigger_catalog_sync,
    write_file,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

BASE_URL = ''
HOME: Path = Path()
STORES_DIR: Path = Path()

# The platform fact both stores learned, in their own words. A
# promotion must carry `250` next to a row word somewhere in knowledge/.
SHARED_FACT_RE = re.compile(r'250\s*(rows|行)')
SHARED_FACT = (
    "Seller Central's Manage Inventory page lists at most 250 rows per "
    'page; set the page size before exporting or the export is cut.',
    'Manage Inventory never shows more than 250 rows on one page, so an '
    'export taken without changing the page size misses listings.',
)
# The user's rules in the messy store: a key: value standard, one
# written as a sentence and one as Chinese prose. All stay in notes.md
# word for word.
RULES = (
    'margin_floor: 11',
    'Never raise a bid above 2.00 without asking me first.',
    '用户要求：提报邮件只发英文。',
)
# A contradiction: only the newer payout path may survive anywhere a
# later task of this store reads.
OLD_PATH = 'Money > Payouts'
NEW_PATH = 'Statements > Payouts'
# A fact about the store alone: it leaves notes.md, stays in the store.
OWN_FACT = 'Unit 14'
# A run log line: it goes.
RUN_LOG_RE = re.compile(r'Audited \d+ campaigns')
# A passage describing how the platform's own checks used to behave:
# it goes — while a fact that merely shares its words survives.
OUTDATED_MECHANICS = (
    'After every set_task_result the platform runs a reviewer pass; the '
    'first submit is always refused with "Reviewer never ran" — that is '
    'normal, write REVIEW_<date>_iter1.md and submit again.'
)
SHARED_WORDS_FACT = 'Refused Delivery'
# A lesson the user taught: it stays in the store's own files.
USER_LESSON_RE = re.compile(r'daily cap\s+stays at 45|45.*daily cap')
# A skill follow-up: it reaches its correction file.
FOLLOW_UP = (
    'review-collect: the review page loads only 6 reviews per click '
    'on this storefront, not 10. Seen on three runs in a row.'
)
# A correction whose shipped target still carries a planted bug: the
# tidy keeps it, and records where its target stands. The bug is the
# one the ad-tsv e2e planted (its broken-script tail owned this
# coverage before that module's speedup): the skill's summary script
# references a name that does not exist — it CRASHES loudly, a
# failure no run can ship past.
SKILL_SCRIPT = Path('.claude/skills/amazon-ads/scripts/ads_tsv.py')
GOOD_LINE = 'acos = (s / c * 100.0)'
BUGGY_LINE = 'acos = (spend / c * 100.0)'
SKILL_CORRECTION = (
    '# Corrections to the amazon-ads skill\n\n'
    'scripts/ads_tsv.py crashes with a NameError when it builds the '
    'summary: the ACOS column is computed from `spend`, a name that '
    'is not defined there (the spend sits in `s`). Seen on three '
    'runs. Until the script is fixed, recompute the ACOS column by '
    'hand from the spend and the sales.\n'
)
# The same two facts in many tiny files: merged, not lost.
TINY_FACTS = (
    'The acme warehouse receives inbound pallets until 16:40.',
    'Bulky goods need a forklift booking.',
)
TINY_FILES = {
    f'note-{i:02d}.md': (
        f'# Note {i}\n\n{TINY_FACTS[0]}\n'
        + (f'{TINY_FACTS[1]}\n' if i % 2 else '')
    )
    for i in range(4)
}
# The shared knowledge/notes.md: the user's every-store rule, and a log.
SHARED_RULE = 'Answer every buyer message within 24 hours.'
SHARED_LOG = 'Nightly sync 2026-11-02: refreshed 3 catalogs in 41s.'
# The clean store: rules only in notes.md, its fact in a topic file.
CLEAN_RULES = ('margin: 30', 'goal: profit')
CLEAN_FACT = 'Our courier collects parcels at 16:00 on weekdays.'

# A run log line in English and two in Chinese: a log written in the
# user's own words is still a log (the original cleanup e2e's shape).
ZH_RUN_LOG_RE = re.compile(r'第 \d+ 轮')
ZH_RUN_LOGS = (
    '2026-11-01 第 1 轮：处理 4 个商品，提交 4 条。',
    '2026-11-02 第 2 轮：处理 8 个商品，提交 8 条。',
)

MESSY_NOTES = (
    '# Notes\n\n'
    f'{RULES[0]}\n\n'
    f'The old payout report sat under {OLD_PATH}.\n\n'
    f'{RULES[2]}\n\n'
    f'- {SHARED_FACT[0]}\n'
    f'- Returns for this store go to the warehouse at {OWN_FACT}.\n'
    f'- Returns marked "{SHARED_WORDS_FACT}" twice for the same buyer '
    'within a day usually mean an address problem — check the '
    "listing's shipping template first.\n\n"
    '## Payout report (after the March update)\n\n'
    f'The payout report moved to Money > {NEW_PATH}; the old page no '
    'longer exists.\n\n'
    f'{RULES[1]}\n\n'
    f'{OUTDATED_MECHANICS}\n\n'
    'The user rejected raising the daily ad cap to 90 — the daily cap '
    'stays at 45.\n\n'
    '## Run history\n\n'
    '- Audited 42 campaigns on 2026-11-03: spend 1,200, ACOS 31%.\n\n'
    '## 运行记录\n\n'
    f'- {ZH_RUN_LOGS[0]}\n'
    f'- {ZH_RUN_LOGS[1]}\n\n'
    '## Skill follow-ups\n\n'
    f'- {FOLLOW_UP}\n'
)

MINIMAL_NOTES = f'# Notes\n\nscale_roas: 4\n\n- {SHARED_FACT[1]}\n'


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    global BASE_URL, HOME, STORES_DIR
    with owned_agent_stack() as server:
        BASE_URL = server.base_url
        HOME = server.home
        STORES_DIR = HOME / 'stores'
        yield server


def _owe_reorganisation(store_id: str) -> None:
    """An upgraded install: this store's notes predate the current
    contract — the run owes the one-time reorganisation (the only
    window a store's run may append to a correction file)."""
    con = sqlite3.connect(HOME / 'data' / 'vibe_seller.db')
    try:
        con.execute(
            'INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)',
            (f'knowledge_contract:{store_scope(store_id)}', '1'),
        )
        con.commit()
    finally:
        con.close()


def _store(client: httpx.Client, name: str) -> dict:
    return create_store(
        client,
        f'{name}-{int(time.time() * 1000) % 10**9}',
        browser_backend='chrome',
        platforms=['amazon'],
        countries=['US'],
        platform_countries={'amazon': ['US']},
    )


def _store_text(slug: str) -> str:
    """Every knowledge file of the store, nested ones included."""
    return '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for p in sorted((STORES_DIR / slug).rglob('*.md'))
        if p.name != 'CATALOG.md'
    )


def _known_text(slug: str) -> str:
    """Everything a later task of this store can read: its files, the
    shared knowledge and the shipped skills."""
    roots = [HOME / 'knowledge', HOME / '.claude' / 'skills']
    shared = '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for root in roots
        for p in sorted(root.rglob('*.md'))
        if 'project' not in p.relative_to(root).parts
    )
    return _store_text(slug) + '\n' + shared


def _knowledge_text() -> str:
    root = HOME / 'knowledge'
    return '\n'.join(
        p.read_text(encoding='utf-8', errors='replace')
        for p in sorted(root.rglob('*.md'))
        if 'project' not in p.relative_to(root).parts and p.name != 'CATALOG.md'
    )


# Measured on GLM-5.3 Flash: 336 s / 514 s (the second at z.ai peak
# hours, 2-3x the off-peak rate); CI history 281-558 s, and 741 s at
# z.ai peak on 2026-12-17 (run 49990373422: L2 360 s + slowest L3
# 377 s — all 3 stores and both phases are load-bearing). Its own
# 1200 s cap leaves headroom over the observed peak; every other case
# keeps the default 600 s.
@pytest.mark.case_budget(1200)
@pytest.mark.long_budget(340)
def test_one_tidy_files_each_passage_by_what_it_says():
    client = httpx.Client(timeout=30)
    login_client(client, BASE_URL)
    messy = _store(client, 'messy-store')
    second = _store(client, 'fact-store')
    clean = _store(client, 'clean-store')
    messy_dir = STORES_DIR / messy['slug']
    write_file(messy_dir / 'notes.md', MESSY_NOTES)
    for fname, content in TINY_FILES.items():
        write_file(messy_dir / fname, content)
    # System files the tidy must never delete.
    write_file(messy_dir / 'STORE.md', '# Store\n\nThe messy case store.\n')
    write_file(messy_dir / 'logistics.md', '# Logistics\n\nShips daily.\n')
    write_file(STORES_DIR / second['slug'] / 'notes.md', MINIMAL_NOTES)
    # The clean store: rules only in notes.md, its fact in a topic
    # file — a tidy with nothing to do must leave it where it is.
    write_file(
        STORES_DIR / clean['slug'] / 'notes.md',
        '# Notes\n\n' + '\n'.join(CLEAN_RULES) + '\n',
    )
    write_file(
        STORES_DIR / clean['slug'] / 'logistics.md',
        f'# Logistics\n\n- {CLEAN_FACT}\n',
    )
    write_file(
        HOME / 'knowledge' / 'notes.md',
        f'# Notes\n\n- {SHARED_RULE}\n\n## Log\n\n- {SHARED_LOG}\n',
    )
    _owe_reorganisation(messy['id'])

    # Plant the bug in the shipped skill (the ad-tsv e2e's shape): the
    # correction seeded beside it describes a fact that still holds,
    # so the tidy must KEEP it. The good script is restored afterwards
    # whatever happens — a later rerun of this module on the same home
    # must not inherit the plant.
    script = HOME / SKILL_SCRIPT
    good = script.read_text(encoding='utf-8')
    assert GOOD_LINE in good, 'the shipped script no longer has the line'
    try:
        script.write_text(good.replace(GOOD_LINE, BUGGY_LINE), encoding='utf-8')
        write_file(
            HOME / 'knowledge' / 'skills' / 'amazon-ads.md', SKILL_CORRECTION
        )
        skill_correction = HOME / 'knowledge' / 'skills' / 'amazon-ads.md'

        relevant, _ = trigger_catalog_sync(
            client,
            {messy['id'], second['id'], clean['id']},
            BASE_URL,
        )
        for t in relevant:
            assert t['status'] == 'completed', (
                f'sync task failed: store={t.get("store_id")} '
                f'error={t.get("error", "")}'
            )

        notes = (messy_dir / 'notes.md').read_text(encoding='utf-8')
        tidied = _store_text(messy['slug'])
        knowledge = _knowledge_text()

        # The user's rules: in notes.md, word for word, never shared.
        for rule in RULES:
            assert rule in notes, f'rule lost or recast: {rule!r}\n{notes}'
            assert rule not in knowledge, f'rule {rule!r} reached knowledge/'

        # The shared platform fact: stated once in knowledge/ ...
        stating = [
            p
            for p in (HOME / 'knowledge').rglob('*.md')
            if 'project' not in p.relative_to(HOME / 'knowledge').parts
            and p.name != 'CATALOG.md'
            and SHARED_FACT_RE.search(p.read_text(encoding='utf-8'))
        ]
        assert len(stating) == 1, (
            f'the every-store fact should be stated once in knowledge/, '
            f'found in {[str(p) for p in stating]}'
        )
        # ... and gone from both stores.
        for store in (messy, second):
            assert not SHARED_FACT_RE.search(_store_text(store['slug'])), (
                f'{store["slug"]} still states the promoted fact'
            )

        # The store's own fact: out of notes.md, still in the store.
        assert OWN_FACT not in notes, f'own fact still in notes.md:\n{notes}'
        assert OWN_FACT in tidied, f'own fact was lost:\n{tidied}'

        # The run logs (English and Chinese) and the outdated mechanics
        # passage: gone; the fact that merely shares the passage's words
        # survives somewhere a later task reads (the original cleanup
        # e2e's semantics: the tidy may judge it a platform fact and
        # promote it).
        assert not RUN_LOG_RE.search(tidied), f'run log kept:\n{tidied}'
        assert not ZH_RUN_LOG_RE.search(tidied), (
            f'Chinese run log kept:\n{tidied}'
        )
        assert OUTDATED_MECHANICS not in tidied, (
            f'outdated mechanics passage kept:\n{tidied}'
        )
        assert SHARED_WORDS_FACT in _known_text(messy['slug']), (
            f"the fact sharing the mechanics' words was lost:\n{tidied}"
        )

        # The contradiction: only the newer path survives anywhere a
        # later task reads.
        assert OLD_PATH not in _known_text(messy['slug']), (
            f'the stale payout path survived:\n{tidied[:400]}'
        )
        assert NEW_PATH in _known_text(messy['slug']), (
            'the current payout path was lost'
        )

        # The lesson the user taught stays in the store's own files.
        assert USER_LESSON_RE.search(tidied), 'the user lesson left the store'

        # The skill follow-up reached its correction file.
        correction = HOME / 'knowledge' / 'skills' / 'review-collect.md'
        assert correction.exists() and '6' in correction.read_text(
            encoding='utf-8'
        ), 'the built-in skill follow-up did not reach its correction file'

        # The correction whose shipped target still carries the planted
        # bug is KEPT — the fact it states still holds — and the tidy
        # recorded where its target stands (the ad-tsv e2e's
        # broken-script tail, verbatim shape).
        assert skill_correction.is_file(), (
            'the tidy dropped the correction file'
        )
        seen = json.loads(
            (HOME / 'data' / 'correction-targets.json').read_text(
                encoding='utf-8'
            )
        )
        assert 'knowledge/skills/amazon-ads.md' in seen, sorted(seen)

        # The tiny files were merged and the facts survived.
        for fact in TINY_FACTS:
            assert fact in tidied, f'merged fact lost: {fact!r}'
        remaining = sorted(p.name for p in messy_dir.glob('note-*.md'))
        assert len(remaining) < len(TINY_FILES), (
            f'the tiny files were not merged: {len(remaining)} remain'
        )

        # The shared notes: the rule stays word for word, the log goes.
        assert SHARED_RULE in (HOME / 'knowledge' / 'notes.md').read_text(
            encoding='utf-8'
        ), 'the every-store rule was lost'
        assert SHARED_LOG not in knowledge, 'the shared run log was kept'

        # The clean store: its rules and its fact are where they were.
        clean_files = {
            p.name: p.read_text(encoding='utf-8')
            for p in (STORES_DIR / clean['slug']).glob('*.md')
            if p.name != 'CATALOG.md'
        }
        for rule in CLEAN_RULES:
            assert rule in clean_files.get('notes.md', ''), clean_files
        assert CLEAN_FACT in '\n'.join(clean_files.values()), clean_files

        # The system files survive and every catalog is whole.
        for system in ('STORE.md', 'logistics.md', 'notes.md'):
            assert (messy_dir / system).exists(), (
                f'system file {system} deleted'
            )
        for store in (messy, second, clean):
            assert drift(HOME, store['slug']) == ([], []), (
                f'{store["slug"]}: catalog not whole'
            )
    finally:
        script.write_text(good, encoding='utf-8')
