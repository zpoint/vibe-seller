"""Shared ad rules, browser-harness js() rule and save-skill warning.

Pins the follow-up learnings from the ad platforms and harness:

- output-spec's shared judgment rules are platform-neutral (a negative
  applies only at the scope where it was added; check existing negatives
  at every blocking scope before harvesting; attribution lags;
  out-of-stock behaviour differs by platform);
- Amazon specifics live in amazon-ads' files (negative scopes, ~14-day
  attribution, out-of-stock stops showing, exact/phrase negation
  behaviour, suppressed listing cannot run ads, data stops ~2 days back,
  new-campaign first two days);
- noon specifics live in noon-ads (campaign-level negatives,
  out-of-stock billing);
- ``js()`` evaluates with ``returnByValue`` (no DOM element across a
  function boundary);
- ``vibe_seller_save_skill`` replaces ``SKILL.md`` verbatim.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SKILLS = _ROOT / 'app' / 'skills_v2'
_ADS = _SKILLS / 'amazon-ads'
_NOON_ADS = _SKILLS / 'noon-ads'


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def _shared_rules() -> str:
    spec = _read(_ADS / 'references' / 'output-spec.md')
    return spec.split('## Shared judgment rules', 1)[1].split(
        '## The report', 1
    )[0]


def test_shared_ad_judgment_rules_are_neutral():
    rules = _shared_rules()
    for phrase in (
        'scope where it was added',
        'campaign-level negative',
        'every scope that can block it',
        'same-string exact negative',
        'Attribution lags',
        'Out-of-stock behaviour differs by platform',
    ):
        assert phrase in rules, phrase
    assert 'noon' not in rules.lower()


def test_amazon_ad_specifics_live_in_amazon_ads():
    toolbox = _read(_ADS / 'references' / 'tuning-toolbox.md')
    for phrase in (
        'campaign-level negative',
        'ad-group-level',
        'Exact does not block word-order variants',
        'gaming keyboard',
        'Phrase can block near variants',
    ):
        assert phrase in toolbox, phrase
    workflow = _read(_ADS / 'references' / 'tuning-workflow.md')
    assert 'about 14 days' in workflow
    thresholds = _read(_ADS / 'references' / 'tuning-thresholds.md')
    assert 'out-of-stock listing stops showing' in thresholds
    assert 'first two days' in thresholds
    skill = _read(_ADS / 'SKILL.md')
    assert 'Compliance before ads' in skill
    assert 'cannot run ads' in skill
    quick = _read(_ADS / 'references' / 'audit-quickref.md')
    assert 'two days back' in quick


def test_noon_ad_specifics_live_in_noon_ads():
    tuning = _read(_NOON_ADS / 'references' / 'ads-tuning.md')
    for phrase in (
        'Negatives live on the campaign',
        'faster than Amazon',
        'keep billing',
    ):
        assert phrase in tuning, phrase
    skill = _read(_NOON_ADS / 'SKILL.md')
    assert 'own noon SKU/product code' in skill


def test_browser_harness_js_element_boundary():
    text = _read(_SKILLS / 'browser-harness' / 'SKILL.md')
    for phrase in (
        'returnByValue',
        'inner IIFE',
        'Object reference chain is too long',
        'getBoundingClientRect()',
    ):
        assert phrase in text, phrase


def test_save_skill_replaces_verbatim():
    text = _read(_SKILLS / 'save-skill' / 'SKILL.md')
    for phrase in (
        'replaces `SKILL.md` verbatim',
        'pass the complete file',
    ):
        assert phrase in text, phrase
