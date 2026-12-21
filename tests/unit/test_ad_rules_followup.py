"""Shared ad rules, browser-harness js() rule and save-skill warning.

Pins the follow-up learnings from the ad platforms and harness:

- a negative applies only at the scope where it was added; check
  existing negatives at both levels before harvesting; Amazon attribution
  lags; out-of-stock ads differ by platform (``output-spec.md`` § Shared
  judgment rules);
- Amazon exact negation does not block word-order variants and phrase
  negation can block near variants (``tuning-toolbox.md``);
- a suppressed listing cannot run ads (``amazon-ads`` SKILL);
- ad data can stop about two days back and a new campaign's first two
  days are empty;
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


def _read(path: Path) -> str:
    return ' '.join(path.read_text(encoding='utf-8').split())


def test_shared_ad_judgment_rules():
    spec = _read(_ADS / 'references' / 'output-spec.md')
    for phrase in (
        'scope where it was added',
        'campaign-level negative',
        'ad-group-level',
        'both',
        'same-string exact negative',
        'about 14 days',
        'Out-of-stock ads differ by platform',
        'billing while out of stock',
    ):
        assert phrase in spec, phrase


def test_amazon_negation_and_listing_rules():
    toolbox = _read(_ADS / 'references' / 'tuning-toolbox.md')
    for phrase in (
        'Exact does not block word-order variants',
        'gaming keyboard',
        'Phrase can block near variants',
    ):
        assert phrase in toolbox, phrase
    skill = _read(_ADS / 'SKILL.md')
    assert 'Compliance before ads' in skill
    assert 'cannot run ads' in skill
    quick = _read(_ADS / 'references' / 'audit-quickref.md')
    assert 'two days back' in quick
    thresholds = _read(_ADS / 'references' / 'tuning-thresholds.md')
    assert 'first two days' in thresholds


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
