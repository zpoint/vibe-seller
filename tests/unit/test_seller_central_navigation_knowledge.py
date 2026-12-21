"""Seller Central navigation facts layered on the generic principles.

The generic principles live in the task prompt (`design_system.md`) and
the generic browser skill (`browser-harness`). `amazon-shared` keeps
only a one-line pointer to them plus Amazon-specific facts, and the
`amazon-sites.md` knowledge records what one marketplace showed:

- Seller Central's own widgets are `kat-*` / `awsui_*` custom elements,
  often inside a shadow root — a shallow `querySelectorAll('a,button')`
  misses them, and a JS `.click()` on a `kat-*` host may do nothing;
- `/myinventory/inventory` (and `?inventoryTab=` variants) redirect to
  `/amazonsell/manage-products?ref=myi`, `/amazonsell/fba-inventory` to
  `/manage/fba-inventory`, and Manage seller fulfilled inventory opens
  `/seller-fulfilled-product/analytics` with an "Error" product tab;
- `fulfilledBy=` query values were not honoured; the choice is a
  `kat-option` in the page's own control;
- the "these paths render under BOTH UI generations" claim is softened.

No store names, ASINs or order ids are pinned here — only page paths.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_APP = Path(__file__).resolve().parents[2] / 'app'
AMAZON_SHARED = _APP / 'skills_v2' / 'amazon-shared' / 'SKILL.md'
AMAZON_SITES = _APP / 'knowledge' / 'common' / 'amazon-sites.md'


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def test_skill_keeps_url_first_for_a_documented_path():
    text = _read(AMAZON_SHARED)
    assert 'Navigate by direct URL first' in text
    assert 'For a known destination just `new_tab(<url>)`' in text
    assert 'Use the menus' in text


def test_skill_points_to_the_generic_principle_and_keeps_amazon_facts():
    text = _read(AMAZON_SHARED)
    assert (
        'instead of guessing URL shapes (browser-harness § Core workflow)'
        in text
    )
    assert '`kat-*`' in text and '`awsui_*`' in text
    assert 'shadow root' in text
    assert 'getBoundingClientRect' in text
    assert 'a JS `.click()` on the host may do nothing' in text


def test_sites_knowledge_records_the_observed_redirects_dated():
    text = _read(AMAZON_SITES)
    for phrase in (
        '/amazonsell/manage-products',
        '/manage/fba-inventory',
        '/seller-fulfilled-product/analytics',
        '2026-12-21',
        '`fulfilledBy=merchant`',
        '`fulfilledBy=all`',
        '`kat-option`',
    ):
        assert phrase in text, f'amazon-sites.md must record {phrase!r}'
    assert 'seen on one marketplace' in text


def test_sites_knowledge_no_longer_claims_every_path_loads_directly():
    text = _read(AMAZON_SITES)
    assert 'These paths render under BOTH UI generations' not in text
    assert 'Most of these paths render under BOTH UI generations' in text
