"""Amazon skills / knowledge match the live Seller Central and Ads pages.

Each assertion pins a fact observed live (dated in the text) or a
correction recorded from real runs, so a later edit that restores the
old instruction fails here:

- `amazon-sites.md` / `amazon-shared`: both UI generations (NGS and
  classic), how to tell and switch (`?ngs_do_not_redirect_flag=1`,
  drawer / header links), the NGS redirects seen on two marketplaces
  2026-12-21, and the login Enter-submit rule.
- `amazon-reports` references: the live report pages (Business Reports
  date pickers never open, Tax Document Library renders all rows with
  17 `<td>`s, listing reports generated nightly per site with `asin1`,
  Report Central `.select-header` + `mousedown` option, Payments Month
  radio click varies, Custom Analytics workbook is not openpyxl-safe).
- `amazon-ads`: bulk export header is row 1, end date is the next
  day's 00:00, two identical exports race, category/auto search-term
  source columns, own-ASIN search term is neither harvest nor negate,
  impression-only tail rule.
- `review-collect`: the `arp` layout, own AUI rating block, alias
  exclusion, ISO dates, and `no_ratings` destructiveness.
- `amazon-fba-inbound`: account check via the header switcher, not the
  body's first words.

No real store names, ASINs or IDs are pinned — only selectors, paths
and rules.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_APP = Path(__file__).resolve().parents[2] / 'app'
_SKILLS = _APP / 'skills_v2'
_KNOWLEDGE = _APP / 'knowledge' / 'common'


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def test_two_generations_and_switching_are_recorded():
    sites = _read(_KNOWLEDGE / 'amazon-sites.md')
    for phrase in (
        '/amazonsell/business?ref=homepage_direct_serve_ngs',
        'ngs_do_not_redirect_flag=1',
        'ngstrim-nav-menu-trigger',
        'navigation-hamburger-menu',
        '/amazonsell/orders/all',
        '/product-search/bulk',
        '/help/hub/support',
        'MYO0002',
        'NGS navigation',
    ):
        assert phrase in sites, f'amazon-sites.md must record {phrase!r}'
    shared = _read(_SKILLS / 'amazon-shared' / 'SKILL.md')
    for phrase in (
        'ngs_do_not_redirect_flag=1',
        'ngstrim-nav-menu-classic-opt-in',
        'menu__hamburger-button',
        'casino-tour-popover',
        '/amazonsell?ref=sc_trim_header',
    ):
        assert phrase in shared, f'amazon-shared must record {phrase!r}'


def test_signin_enter_submit_rule_is_recorded():
    shared = _read(_SKILLS / 'amazon-shared' / 'SKILL.md')
    ziniao = _read(_KNOWLEDGE / 'ziniao-browser.md')
    assert 'requestSubmit()' in shared
    assert 'silently no-op' in shared
    assert 'press enter inside the password field' in ziniao.lower()
    assert 'silently no-op' in ziniao
    assert 'click the sign-in / submit button directly' not in ziniao.lower()


def test_report_references_record_the_live_page_facts():
    sc = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'seller-central-reports.md'
    )
    for phrase in (
        'no Load More button and',
        '17 `<td>`',
        'Product Ads VAT Credit Note',
        'Each site generates its own report every night',
        '`asin1`',
        'never open',
        'unsettled',
    ):
        assert phrase in sc, f'seller-central-reports must record {phrase!r}'
    ful = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'fulfillment-reports.md'
    )
    for phrase in (
        '.select-header',
        'mousedown',
        'fulfillment-center-id',
        'STORAGE_FEE_CHARGES',
        'account-level',
    ):
        assert phrase in ful, f'fulfillment-reports must record {phrase!r}'
    pay = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'payments-repository.md'
    )
    for phrase in (
        'varies by account/session',
        '2 = month',
        '3 = year',
        'transaction release date',
        'thousands separators',
    ):
        assert phrase in pay, f'payments-repository must record {phrase!r}'
    ca = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'custom-analytics.md'
    )
    assert 'Invalid datetime value Total' in ca


def test_ads_references_record_the_export_and_search_term_corrections():
    reading = _read(
        _SKILLS / 'amazon-ads' / 'references' / 'mechanics-reading.md'
    )
    for phrase in (
        'row 1 of each sheet is the header',
        "end date is the next day's 00:00",
        'Queue two identical exports',
        'Category-targeting rows carry an empty keyword text',
        '拓展商品投放名称',
        'Our own ASIN as a search term is not a competitor term',
    ):
        assert phrase in reading, f'mechanics-reading must record {phrase!r}'
    spec = _read(_SKILLS / 'amazon-ads' / 'references' / 'output-spec.md')
    for phrase in (
        'impression-only tail',
        'terms captured',
        'Our own ASIN',
        'auto-target row',
    ):
        assert phrase in spec, f'output-spec must record {phrase!r}'


def test_review_collect_records_arp_aui_alias_and_date_rules():
    quick = _read(
        _SKILLS / 'review-collect' / 'references' / 'collect-quickref.md'
    )
    for phrase in (
        'article.arp-review',
        'arp-load-more-reviews',
        'it only reacts to a JS `.click()`',
        'data-csa-c-owner="CustomerReviews"',
        'amzn1.asin.<ASIN>',
        'input#ASIN',
        'alias',
        'Exclude the alias from',
        'no_ratings: true',
        'delete',
        'YYYY-MM-DD',
        '0 rows on a rendered page is a gap',
    ):
        assert phrase in quick, f'collect-quickref must record {phrase!r}'
    spec = _read(_SKILLS / 'review-collect' / 'references' / 'output-spec.md')
    for phrase in ('ISO `YYYY-MM-DD` only', 'alias', 'no_ratings: true'):
        assert phrase in spec, f'output-spec must record {phrase!r}'
    skill = _read(_SKILLS / 'review-collect' / 'SKILL.md')
    for phrase in ('arp', 'alias ASINs excluded', 'no_ratings'):
        assert phrase in skill, f'review-collect SKILL must record {phrase!r}'


def test_fba_inbound_account_check_uses_the_switcher_not_body_text():
    fba = _read(_SKILLS / 'amazon-fba-inbound' / 'SKILL.md')
    assert '.dropdown-account-switcher-header' in fba
    assert (
        'The first words of `document.body.innerText` are the account'
        not in fba
    )
