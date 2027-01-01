"""Durable rules for the Amazon skills and Seller Central knowledge.

These pin the rules this refresh changed — two-generation switching and
its scope, the sign-in submit exception, the report-page mechanics, the
ads export/search-term rules, the review-collect Amazon rules, the FBA
account check — plus two guards: no one-session pixel coordinates in the
navigation docs, and no one-session class names or popover names.

Assertions target rules and selectors, not prose wording or values seen
in a single session.
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.unit

_APP = Path(__file__).resolve().parents[2] / 'app'
_SKILLS = _APP / 'skills_v2'
_KNOWLEDGE = _APP / 'knowledge' / 'common'


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def _raw(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def test_switching_flag_is_scoped_and_redirects_are_pointed_to():
    shared = _read(_SKILLS / 'amazon-shared' / 'SKILL.md')
    sites = _read(_KNOWLEDGE / 'amazon-sites.md')
    verification = _read(
        _SKILLS / 'amazon-listing' / 'references' / 'verification.md'
    )
    assert 'for any page' not in shared and 'for any page' not in sites
    assert 'served under the NGS trim' in shared
    assert 'flag is dropped' in shared
    assert 'served under the NGS trim' in sites
    assert 'flag is dropped' in sites
    # §4a must point at NGS redirects instead of promising every path loads.
    assert 'some NGS paths redirect' in shared
    assert 'paths underneath do not' not in shared
    assert 'renders under the `ngstrim` trim on an NGS session' not in (
        verification
    )
    # The redirect facts stay recorded (two marketplaces, dated).
    for phrase in (
        '/amazonsell/manage-products',
        '/manage/fba-inventory',
        '/product-search/bulk',
        'seen on two marketplaces',
    ):
        assert phrase in sites, f'amazon-sites.md must record {phrase!r}'


def test_manual_signin_uses_enter_and_the_exception_is_scoped():
    shared = _read(_SKILLS / 'amazon-shared' / 'SKILL.md')
    ziniao = _read(_KNOWLEDGE / 'ziniao-browser.md')
    raw = _raw(_SKILLS / 'amazon-shared' / 'SKILL.md')
    # The manual snippet submits via requestSubmit(), not a raw click.
    assert 'requestSubmit()' in shared
    assert "querySelector('#signInSubmit'); if(b) b.click()" not in shared
    assert 'sign-in / OTP submit' in shared
    assert 'sign-in form only' in shared
    # The OTP section follows the same rule.
    assert 'OTP field or with the enclosing form' in shared
    # The skill states how things are, not the record of one run.
    assert not re.search(r'20\d\d-\d\d-\d\d', raw)
    # Generic browser guidance stays method-neutral; the Amazon example
    # carries the no-op/Enter detail.
    assert 'click the Sign-in / Submit button' in ziniao
    assert 'On Amazon Seller Central a click on the Sign-in button' in ziniao
    assert 'Submit by pressing Enter' not in ziniao
    # Backend-neutral sign-in principle, with Ziniao as the worked example.
    assert "Use whatever the store's browser already provides" in shared
    assert (
        'ask the user' in shared
        and "to complete that step in the store's browser window" in shared
    )
    assert "doesn't advance the page twice" in shared
    assert 'Never type, read out, or look elsewhere for a credential' in shared
    # The frontmatter description is neutral too (no Ziniao-only rule).
    desc = re.search(r'^description: "(.*)"$', raw, re.M).group(1)
    assert 'browser already provides' in desc
    assert 'Ziniao-stored-else-human' not in raw
    # Never "stop: environment broken" merely because no Ziniao panel showed.
    assert 'Ziniao-ish' not in shared
    assert 'suspect the environment rather than the account' not in shared
    assert 'navigator.webdriver' in shared
    assert 'A missing Ziniao panel is not, by itself, a broken environment' in (
        shared
    )
    # Ziniao parts stay as the worked example.
    for phrase in (
        'How this looks on Ziniao (worked example)',
        '紫鸟验证码服务',
        '已托管账号Passkey',
    ):
        assert phrase in raw, f'amazon-shared must record {phrase!r}'
    # bh_signin's broken_env message names what it saw, not a backend.
    signin = _raw(_SKILLS / 'browser-harness' / 'scripts' / 'bh_signin.py')
    assert 'the Ziniao layer did not load' not in signin
    assert 'navigator.webdriver=true' in signin


def test_report_reference_rules():
    sc = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'seller-central-reports.md'
    )
    for phrase in (
        'no Load More button',
        'check for a recent row first',
        '`asin1`',
        'In the session seen',
        'unsettled partial day',
    ):
        assert phrase in sc, f'seller-central-reports must record {phrase!r}'
    assert 'never open' not in sc
    ful = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'fulfillment-reports.md'
    )
    for phrase in (
        '.select-header',
        'mousedown',
        'fulfillment-center-id',
        'STORAGE_FEE_CHARGES',
        'in the session seen',
    ):
        assert phrase in ful, f'fulfillment-reports must record {phrase!r}'
    pay = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'payments-repository.md'
    )
    for phrase in (
        'Try a JS `.click()` on the `kat-radiobutton` host first',
        'shadow root',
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


def test_ads_rules():
    reading = _read(
        _SKILLS / 'amazon-ads' / 'references' / 'mechanics-reading.md'
    )
    for phrase in (
        'row 1 of each sheet is the header',
        "end date is the next day's 00:00",
        'If one job sits in `Downloading`',
        'Category-targeting rows carry an empty keyword text',
        '拓展商品投放名称',
        'Our own ASIN as a search term is not a competitor term',
    ):
        assert phrase in reading, f'mechanics-reading must record {phrase!r}'
    assert 'Queue two identical exports and take whichever lands first' not in (
        reading
    )
    spec = _read(_SKILLS / 'amazon-ads' / 'references' / 'output-spec.md')
    assert 'impression-only tail' in spec
    assert 'terms captured' in spec
    assert 'listed individually' in spec
    assert 'merged impression-only' in spec
    assert 'On Amazon, our own ASIN' in spec
    assert 'auto-target row' in spec
    audit = _read(_SKILLS / 'amazon-ads' / 'references' / 'audit-quickref.md')
    assert 'both** the SP and SB search-term datasets in that one' in audit
    sc = _read(
        _SKILLS / 'amazon-reports' / 'references' / 'seller-central-reports.md'
    )
    assert 'dedupe on `asin1`' in sc


def test_review_collect_amazon_rules():
    quick_path = (
        _SKILLS / 'review-collect' / 'references' / 'collect-quickref.md'
    )
    quick = _read(quick_path)
    for phrase in (
        'article.arp-review',
        'arp-load-more-reviews',
        'parseInt(',
        'data-csa-c-owner="CustomerReviews"',
        'amzn1.asin.<ASIN>',
        'link[rel=canonical]',
        'input#ASIN',
        'Exclude the alias from',
        'no_ratings: true',
        'delete',
        'YYYY-MM-DD',
        'cr-filter-info-review-rating-count',
    ):
        assert phrase in quick, f'collect-quickref must record {phrase!r}'
    # The histogram parser must not map a "NN%" string with Number().
    assert '.map(Number)' not in quick
    assert 'own.querySelector' in quick
    for phrase in (
        'about 90 min',
        'per exit IP',
        'one shared token bucket',
        'per storefront',
        'dedupe',
    ):
        assert phrase in quick, f'collect-quickref must record {phrase!r}'
    spec = _read(_SKILLS / 'review-collect' / 'references' / 'output-spec.md')
    for phrase in ('ISO `YYYY-MM-DD` only', 'alias', 'no_ratings: true'):
        assert phrase in spec, f'output-spec must record {phrase!r}'
    skill = _read(_SKILLS / 'review-collect' / 'SKILL.md')
    for phrase in ('arp', 'alias ASINs excluded', 'no_ratings'):
        assert phrase in skill, f'review-collect SKILL must record {phrase!r}'
    assert 'arp layout' not in quick


def test_fba_inbound_account_check_uses_the_switcher():
    fba = _read(_SKILLS / 'amazon-fba-inbound' / 'SKILL.md')
    assert '.dropdown-account-switcher-header' in fba
    assert 'are the account nickname and the marketplace' not in fba


def test_no_pixel_coordinates_or_one_session_class_names_in_docs():
    """The navigation docs describe patterns, not one session's pixels."""
    checked = [
        _KNOWLEDGE / 'amazon-sites.md',
        _SKILLS / 'amazon-listing' / 'references' / 'verification.md',
        _SKILLS / 'amazon-shared' / 'SKILL.md',
        _SKILLS / 'amazon-reports' / 'SKILL.md',
    ]
    forbidden = re.compile(
        r'x≈|\bx\s*[<>]\s*\d{3,}|width=\d{3,}|height=\d{3,}|\bCSS-px\b'
        r'|\b1920\b|menu__hamburger-button|casino-tour-popover'
        r'|ngstrim-nav-menu-classic-opt-in'
    )
    for path in checked:
        hit = forbidden.search(_raw(path))
        assert hit is None, (
            f'{path.name} keeps one-session detail {hit.group(0)!r}'
        )
