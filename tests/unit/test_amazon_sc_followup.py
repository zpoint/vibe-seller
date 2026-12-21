"""Amazon platform knowledge added after the Seller Central refresh (#541).

Pins the durable identifiers and facts a Seller Central task relies on:

- review-collect: variation siblings share one rating pool and are not
  aliases (never dropped, never `no_ratings`);
- amazon-listing: suppression / compliance codes, Image Manager and the
  front-end "Currently unavailable" troubleshooting order;
- amazon-reports: the homepage sales card and Manage Orders page
  mechanics; FBA removal / disposal orders and their report XHR;
- amazon-shared: Case Lobby and Account Health page mechanics.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SKILLS = _ROOT / 'app' / 'skills_v2'
_KNOWLEDGE = _ROOT / 'app' / 'knowledge' / 'common'


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def test_variation_siblings_share_one_rating_pool():
    quick = _read(
        _SKILLS / 'review-collect' / 'references' / 'collect-quickref.md'
    )
    for phrase in (
        'Variation siblings are not aliases',
        'shares one rating pool',
        'no_ratings',
        '#productTitle',
        'input#ASIN',
    ):
        assert phrase in quick, phrase


def test_listing_suppression_codes_and_image_manager():
    text = _read(_SKILLS / 'amazon-listing' / 'references' / 'verification.md')
    for phrase in (
        'Suppression and compliance codes',
        '100720',
        '100581',
        '18320',
        '100390',
        '100613',
        'long edge under 1000 px',
        '/imaging/manage',
        '/media/status',
        'gp/offer-listing/<ASIN>',
        'getListingsV2',
        'ue_mid',
    ):
        assert phrase in text, phrase


def test_seller_central_homepage_card_and_manage_orders():
    text = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'seller-central-reports.md'
    )
    for phrase in (
        'global-sales-widget-body-container',
        'myo-table-date-range',
        'myo-table-results-per-page',
        'no orders found',
        r'dedupe on `\d{3}-\d{7}-\d{7}`',
        'UTC+4',
        'UTC+3',
    ):
        assert phrase in text, phrase
    # The custom-range failure lives once, in the shared knowledge file.
    sites = _read(_KNOWLEDGE / 'amazon-sites.md')
    assert '#myo-date-range-from-cal' in sites
    assert 'reads typed dates' not in sites


def test_fba_removal_orders_and_report_xhr():
    text = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'fulfillment-reports.md'
    )
    for phrase in (
        '/recoveryui/removal-order/create',
        'elementFromPoint',
        'kat-input[type=number]',
        'FNSKU',
        'getOnlineReportRecords',
        'manageinventoryhealth',
        'DESTROY',
        '181',
        '429',
    ):
        assert phrase in text, phrase


def test_case_lobby_and_account_health_reference():
    path = (
        _SKILLS
        / 'amazon-shared'
        / 'references'
        / 'case-lobby-and-compliance.md'
    )
    text = _read(path)
    for phrase in (
        '&page=N',
        'caseID=<number>',
        'kat-button[label=Reply]',
        'regulatory-compliance',
        'ahd-product-policy-table-row-wrapper',
        'ahd-pp-pagination-katal-control',
        'flyoutPanelContent',
        'sellercentral.amazon.<tld>',
    ):
        assert phrase in text, phrase
    assert '<sc-host>' not in text
    shared = _read(_SKILLS / 'amazon-shared' / 'SKILL.md')
    assert 'references/case-lobby-and-compliance.md' in shared
    manifest = (_SKILLS / 'MANIFEST.txt').read_text(encoding='utf-8')
    assert 'amazon-shared/references/case-lobby-and-compliance.md' in manifest
