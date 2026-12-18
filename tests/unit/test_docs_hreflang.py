"""Unit tests for the docs site's language signals (docs_hreflang.py).

Search engines pair a page's zh and en versions only through hreflang
links with fully-qualified URLs; Material writes them relative.
"""

import pytest

from docs_hreflang import localize_head

SITE = 'https://docs.vibe-sellers.com/'

PAIRED_ZH = (
    '<link rel="canonical" href="https://docs.vibe-sellers.com/install/">\n'
    '<link rel="alternate" href="./" hreflang="zh">\n'
    '<link rel="alternate" href="../en/install/" hreflang="en">\n'
)


@pytest.mark.unit
def test_relative_links_become_absolute_and_x_default_is_english():
    out = localize_head(PAIRED_ZH, SITE + 'install/')
    assert 'href="https://docs.vibe-sellers.com/install/" hreflang="zh"' in out
    assert (
        'href="https://docs.vibe-sellers.com/en/install/" hreflang="en"' in out
    )
    assert (
        'href="https://docs.vibe-sellers.com/en/install/" hreflang="x-default"'
        in out
    )
    assert 'href="./"' not in out


@pytest.mark.unit
def test_english_page_resolves_against_its_own_url():
    head = (
        '<link rel="alternate" href="../../install/" hreflang="zh">\n'
        '<link rel="alternate" href="./" hreflang="en">\n'
    )
    out = localize_head(head, SITE + 'en/install/')
    assert 'href="https://docs.vibe-sellers.com/install/" hreflang="zh"' in out
    assert (
        'href="https://docs.vibe-sellers.com/en/install/" hreflang="en"' in out
    )


@pytest.mark.unit
def test_homepage_root_paths_resolve_to_the_site():
    head = (
        '<link rel="alternate" href="/" hreflang="zh">\n'
        '<link rel="alternate" href="/en/" hreflang="en">\n'
    )
    out = localize_head(head, SITE)
    assert 'href="https://docs.vibe-sellers.com/" hreflang="zh"' in out
    assert (
        'href="https://docs.vibe-sellers.com/en/" hreflang="x-default"' in out
    )


@pytest.mark.unit
def test_x_default_is_added_once():
    once = localize_head(PAIRED_ZH, SITE + 'install/')
    assert localize_head(once, SITE + 'install/').count('x-default') == 1


@pytest.mark.unit
def test_english_only_page_points_its_zh_copy_at_the_english_url():
    head = (
        '<link rel="canonical" href="https://docs.vibe-sellers.com/agents/">\n'
        '<link rel="alternate" href="./" hreflang="zh">\n'
        '<link rel="alternate" href="../en/agents/" hreflang="en">\n'
    )
    out = localize_head(head, SITE + 'agents/', english_only=True)
    assert (
        '<link rel="canonical" href="https://docs.vibe-sellers.com/en/agents/">'
        in out
    )
    assert 'hreflang' not in out


@pytest.mark.unit
def test_head_without_language_links_is_unchanged():
    head = '<link rel="canonical" href="https://docs.vibe-sellers.com/x/">\n'
    assert localize_head(head, SITE + 'x/') == head
