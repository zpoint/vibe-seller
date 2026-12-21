"""Seller Central navigation facts layered on the generic principles.

The generic principles live in the task prompt (`design_system.md`) and
the generic browser skill (`browser-harness`). `amazon-shared` keeps
only a one-line pointer to them plus Amazon-specific facts, and the
`amazon-sites.md` knowledge records:

- Seller Central's own widgets are `kat-*` / `awsui_*` custom elements,
  often inside a shadow root — a shallow `querySelectorAll('a,button')`
  misses them, and a JS `.click()` on a `kat-*` host may do nothing;
- `/myinventory/inventory` (and `?inventoryTab=` variants) redirect to
  `/amazonsell/manage-products?ref=myi`, `/amazonsell/fba-inventory` to
  `/manage/fba-inventory`, and Manage seller fulfilled inventory opens
  `/seller-fulfilled-product/analytics` with an "Error" product tab;
- `fulfilledBy=` query values were not honoured; the choice is a
  `kat-option` in the page's own control;
- Manage Products rows: the Actions button sits at the far right, its
  menu items are plain SPANs, and the page's `/myinventory/gql` rows
  carry per-channel availability; the listing edit offer workflow URL;
- the "these paths render under BOTH UI generations" claim is softened.

No store names, ASINs or order ids are pinned here — only page paths.
"""

from pathlib import Path
import re

import pytest

from app.mcp_tool_schemas import TOOLS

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
    # Observed on two marketplaces (AE and US) on 2026-12-21, not one.
    assert 'seen on two marketplaces' in text
    assert (
        'sellercentral.amazon.ae' in text and 'sellercentral.amazon.com' in text
    )


def test_sites_knowledge_no_longer_claims_every_path_loads_directly():
    text = _read(AMAZON_SITES)
    assert 'These paths render under BOTH UI generations' not in text
    assert 'Most of these paths render under BOTH UI generations' in text


def test_sites_knowledge_records_the_manage_products_actions_menu():
    text = _read(AMAZON_SITES)
    for phrase in (
        'button[aria-label="Actions dropdown"]',
        'past the right edge of the window',
        'widen the viewport',
        'plain SPANs in the page DOM',
        'click it with the tab in front in the same call',
        'confirm the page text changed',
    ):
        assert phrase in text, f'amazon-sites.md must record {phrase!r}'
    for incident in ('x≈1972', '2400×1300', 'Edit shipping', 'no new tab'):
        assert incident not in text, f'amazon-sites.md keeps {incident!r}'


def test_listing_skill_description_triggers_on_fulfillment_channel():
    """The skill that carries fulfillment-channel.md must advertise it.

    The reference exists inside `amazon-listing`; a diagnosis task only
    finds it when the skill description mentions fulfillment channel /
    offer state, and the description stays within the 1024-char schema
    limit.
    """
    text = (_APP / 'skills_v2' / 'amazon-listing' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    desc = re.search(r'^description: "(.*)"$', text, re.M).group(1)
    assert len(desc) <= 1024
    for phrase in (
        'fulfillment channel and offer state',
        'FBA vs seller-fulfilled',
        'why an order arrives seller-fulfilled',
        'diagnose a listing',
    ):
        assert phrase in desc, f'skill description must mention {phrase!r}'


def test_set_task_result_description_says_record_once_evidence_answers():
    tool = next(t for t in TOOLS if t['name'] == 'vibe_seller_set_task_result')
    desc = ' '.join(tool['description'].split())
    for phrase in (
        'Record it as soon as the evidence answers',
        "the user's question",
        'what it rests on',
        'how confident you are',
        'the one check that would settle anything still open',
        'and who can do it',
        'A wider scope than the question asked for',
        'add one plain line at the end of the result offering it',
        'finish the task without starting it',
        'call this again with the updated result',
        'the user reads the latest one',
        'further checks are refinements rather than blockers',
        'When the user asks how to fix something, the answer is the fix path',
        'opening the form to check it belongs to making the change, '
        'a separate request',
    ):
        assert phrase in desc, f'set_task_result must say {phrase!r}'


def test_sites_knowledge_records_manage_products_gql_and_edit_workflow():
    text = _read(AMAZON_SITES)
    for phrase in (
        '/myinventory/gql',
        '`fulfillmentChannelName`',
        '`drain_events()`',
        '`/interactive/listing/workflow/edit/offer?sku=<SKU>`',
    ):
        assert phrase in text, f'amazon-sites.md must record {phrase!r}'
    assert 'did not open its fields in the tested session' not in text
