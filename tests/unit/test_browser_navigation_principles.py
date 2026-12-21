"""Platform-neutral browser navigation principles (browser-harness).

The generic browser skill carries the rules that apply on every
platform — Amazon, noon, or elsewhere:

- a destination that isn't documented, or a URL that 404s or redirects
  somewhere unexpected, is reached by taking the control from the page
  it lives on (row actions, menus, links) instead of guessing URLs;
- when stuck on where a page lives, the platform's own official help
  (a web search, then a fetch) is a source for the current path;
- after a click, confirm the state changed, and screenshot when the
  text alone does not show it;
- the same check failing again and again means a different approach,
  else report and hand the remaining step to the user with the exact
  click they can do.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SKILL = (
    Path(__file__).resolve().parents[2]
    / 'app'
    / 'skills_v2'
    / 'browser-harness'
    / 'SKILL.md'
)


def _text() -> str:
    return ' '.join(_SKILL.read_text(encoding='utf-8').split())


def test_unknown_or_404_destination_uses_the_page_control():
    text = _text()
    assert "When a destination isn't known" in text
    assert '404s or redirects somewhere unexpected' in text
    assert 'take the control from the page it lives on' in text
    assert 'row' in text and 'menu item' in text and 'link on the page' in text
    assert 'instead of guessing URL shapes' in text


def test_stuck_on_a_path_official_help_is_a_source():
    text = _text()
    assert (
        "platform's own official help is a source for the current path" in text
    )
    assert 'WebSearch' in text and 'WebFetch' in text


def test_web_tools_down_falls_back_to_the_browser():
    text = _text()
    assert 'If the web tools cannot search or fetch, use the browser' in text
    assert "whatever search engine this machine's network reaches" in text
    assert 'Google behind a proxy or abroad' in text
    assert 'Baidu' in text and 'Bing' in text
    assert "platform's help page directly" in text


def test_click_confirms_state_and_screenshots_when_text_is_silent():
    text = _text()
    assert 'After a click, confirm the state changed' in text
    assert 'aria-expanded' in text
    assert 'take a screenshot when the text alone does not show it' in text


def test_same_check_failing_means_another_way_or_hand_over():
    text = _text()
    assert 'When the same check keeps failing' in text
    assert 'try a different approach' in text
    assert 'hand the remaining step to the user' in text
    assert 'the exact click they can do' in text
