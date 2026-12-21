"""Pins the noon skill/knowledge facts re-verified live on 2026-12-21.

Each test pins a durable fact or the rule a helper/snippet follows —
live paths and selectors, a live count never committed, the month
picker's locator, the store-switch helper's click-and-poll contract.
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SKILLS = _ROOT / 'app' / 'skills_v2'
_KNOWLEDGE = _ROOT / 'app' / 'knowledge'
_NOON_MD = sorted(
    list(_SKILLS.glob('noon-*/SKILL.md'))
    + list(_SKILLS.glob('noon-*/references/*.md'))
    + [_KNOWLEDGE / 'common' / 'noon-sites.md']
)


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def test_payments_paths_are_the_live_ones():
    sites = _read(_KNOWLEDGE / 'common' / 'noon-sites.md')
    shared = _read(_SKILLS / 'noon-shared' / 'SKILL.md')
    for text in (sites, shared):
        assert '/statement-of-account/' in text
        assert 'finance.noon.partners/en/invoices-and-creditnotes' in text
        assert '/exports/' in text
    assert '| SOA | `/soa` |' not in sites
    assert 'My Stores' not in sites


def test_sidebar_switch_rules_and_catalog_labels():
    shared = _read(_SKILLS / 'noon-shared' / 'SKILL.md')
    assert '`.ns-store-list__item`' in shared
    assert 'Showing 1 to 20 of N entries' in shared
    assert 'Search for SKU here...' in shared
    helper = _read(_SKILLS / 'noon-shared' / 'scripts' / 'bh_noon_catalog.py')
    switch = helper.split('def _switch')[1].split('\nnew_tab')[0]
    # JS click of the flag-matching entry, never a coordinate click, and
    # a visibility guard + flag poll rather than a fixed sleep.
    assert 'click_at_xy' not in switch
    assert '.click()' in switch
    assert '.width' in switch and '.height' in switch
    assert '_country() == cc' in switch
    assert 'time.sleep(4)' not in switch


def test_no_live_catalogue_count_in_noon_docs():
    # The catalogue size of a live store is customer data: never ship it.
    for path in _NOON_MD:
        text = _read(path)
        for pattern in (
            r'\ball \d+ entries\b',
            r'Showing 1 to 20 of \d+ entries',
        ):
            hit = re.search(pattern, text)
            assert not hit, (
                f'{path.relative_to(_ROOT)} carries a live catalogue '
                f'count: {hit.group(0)!r}'
            )


def test_fee_reports_month_picker_is_not_located_as_an_antd_select():
    fee = _read(_SKILLS / 'noon-fbn' / 'references' / 'fee-reports.md')
    # category / report are .ant-select; the month control is .ant-picker
    assert "click(select_by_text('Select a category')" in fee
    assert "click(select_by_text('Select a report')" in fee
    assert "click(by_placeholder('Select month')" in fee
    assert "select_by_text('Select month')" not in fee
    assert 'def by_placeholder(' in fee
    assert 'Monthly Storage Charge Report' in fee


def test_fee_reports_snippet_is_valid_python():
    fee = _read(_SKILLS / 'noon-fbn' / 'references' / 'fee-reports.md')
    blocks = re.findall(
        r"```bash\nbrowser-use <<'PY'\n(.*?)\nPY\n```", fee, re.DOTALL
    )
    assert blocks, 'fee-reports snippet block not found'
    compile(blocks[0], 'fee-reports-snippet', 'exec')


def test_no_viewport_pixel_constants_in_noon_docs():
    pattern = re.compile(
        r'\d{3,4}\s*px\b|\d+\s*×\s*\d+|[xy]\s*≈|width=\d{3,4}|height=\d{3,4}'
    )
    for path in _NOON_MD:
        hit = pattern.search(_read(path))
        assert not hit, (
            f'{path.relative_to(_ROOT)} carries a viewport constant: '
            f'{hit.group(0)!r}'
        )


def test_noon_ads_and_exports_facts():
    ads = _read(_SKILLS / 'noon-ads' / 'SKILL.md')
    assert 'Campaign Performance' in ads
    assert 'Budget Management Is No Longer Available' in ads
    assert 'CountrySwitcher_flagImage' in ads
    exports = _read(_SKILLS / 'noon-ads' / 'references' / 'exports.md')
    assert 'Bulk Update' in exports
    exports_skill = _read(_SKILLS / 'noon-exports' / 'SKILL.md')
    assert 'from_date' in exports_skill and 'to_date' in exports_skill
    assert (
        _SKILLS / 'noon-exports' / 'references' / 'sales-export.md'
    ).is_file()
    manifest = _read(_SKILLS / 'MANIFEST.txt').split()
    assert 'noon-exports/references/sales-export.md' in manifest


def test_fbn_wizard_and_status():
    fbn = _read(_SKILLS / 'noon-fbn' / 'SKILL.md')
    assert 'Select in the UI' in fbn
    assert 'Upload an Excel' in fbn
    assert 'Pending slot approval' in fbn
    assert 'Expired' in fbn
    assert re.search(r'<details>.*?Logistics Mode.*?</details>', fbn, re.S)


def test_listing_wizard_and_offer_note():
    listing = _read(_SKILLS / 'noon-listing' / 'SKILL.md')
    wizard = _read(_SKILLS / 'noon-listing' / 'references' / 'click-wizard.md')
    assert 'Product Identity' in listing and 'Offer Details' in listing
    assert 'Product Identity' in wizard
    assert 'Create & Continue' in wizard
    assert re.search(
        r'<details>.*?Category.*?Brand.*?Identity.*?</details>', wizard, re.S
    )
    assert 'Offer notes are no longer' in listing
    assert '353-character limit' not in listing
    assert 'A+ Content' in listing
    assert 'live_status=<' not in listing
    nis = _read(_SKILLS / 'noon-listing' / 'references' / 'nis-import.md')
    assert 'NIS Create/Update' in nis
