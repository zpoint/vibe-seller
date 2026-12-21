"""Pins the noon skill/knowledge facts re-verified live on 2026-12-21.

Each assertion is a fact the live noon portal (SA + AE) contradicted the
old shipped text on. They keep a later edit from quietly restoring a
stale URL, control or claim.
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SKILLS = _ROOT / 'app' / 'skills_v2'
_KNOWLEDGE = _ROOT / 'app' / 'knowledge'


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


def test_sidebar_switch_and_catalog_count():
    shared = _read(_SKILLS / 'noon-shared' / 'SKILL.md')
    assert '`.ns-store-list__item`' in shared
    assert 'JS-click' in shared
    assert 'Showing 1 to 20 of N entries' in shared
    assert 'Search for SKU here...' in shared
    assert 'did not filter' in shared
    helper = _read(_SKILLS / 'noon-shared' / 'scripts' / 'bh_noon_catalog.py')
    switch = helper.split('def _switch')[1]
    assert 'fs[i].click()' in switch
    assert '_country() == cc' in switch


def test_noon_ads_and_exports_facts():
    ads = _read(_SKILLS / 'noon-ads' / 'SKILL.md')
    assert 'Campaign Performance' in ads
    assert 'Budget Management Is No Longer Available' in ads
    assert 'CountrySwitcher_flagImage' in ads
    exports = _read(_SKILLS / 'noon-ads' / 'references' / 'exports.md')
    assert 'Bulk Update' in exports
    assert re.search(r'export campaigns', exports, re.I)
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
    assert 'A{8 digits}PN' in fbn
    assert '4-step wizard' not in fbn.split('<details>')[0]
    fee = _read(_SKILLS / 'noon-fbn' / 'references' / 'fee-reports.md')
    assert 'Monthly Storage Charge Report' in fee
    assert 'var e=(function()' not in fee
    assert 'any open dropdown' in fee.lower()


def test_listing_wizard_and_offer_note():
    listing = _read(_SKILLS / 'noon-listing' / 'SKILL.md')
    wizard = _read(_SKILLS / 'noon-listing' / 'references' / 'click-wizard.md')
    assert 'Product Identity' in listing and 'Offer Details' in listing
    assert 'Product Identity' in wizard
    assert 'Create & Continue' in wizard
    assert 'Offer notes are no longer' in listing
    assert 'Step 1 — Category' not in wizard
    assert '353-character limit' not in listing
    assert 'A+ Content' in listing
    nis = _read(_SKILLS / 'noon-listing' / 'references' / 'nis-import.md')
    assert 'NIS Create/Update' in nis
    assert 'Type▼' in nis
