"""Language signals in each page's head, for search engines.

MkDocs Material writes one ``<link rel="alternate" hreflang=…>`` per
language, with the same relative link its language switcher uses
(``../en/install/``). Search engines read hreflang only from
fully-qualified URLs, so ``localize_head`` resolves each one against the
page's canonical URL and adds ``x-default`` — the English page — for
readers whose language is neither. The switcher in the header keeps its
relative links, so a local ``mkdocs serve`` still switches inside the
preview.

A page with no ``.en.md`` sibling is English text that the zh build also
serves, as a fallback, at ``/<page>/`` beside ``/en/<page>/``. Those two
copies are one English page: both name the ``/en/`` URL as canonical and
carry no language pair.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

# The language a reader with neither language is sent to.
DEFAULT_LANG = 'en'

_ALTERNATE = re.compile(
    r'<link rel="alternate" href="([^"]*)" hreflang="([^"]+)">'
)
_CANONICAL = re.compile(r'<link rel="canonical" href="[^"]*">')


def _tag(href: str, lang: str) -> str:
    return f'<link rel="alternate" href="{href}" hreflang="{lang}">'


def localize_head(
    html: str, page_url: str, *, english_only: bool = False
) -> str:
    """Make the hreflang links absolute and add ``x-default``.

    ``page_url`` is the page's own absolute URL. With ``english_only``
    the language pair is dropped and the canonical link names the
    English page instead.
    """
    links: dict[str, str] = {}

    def absolute(match: re.Match[str]) -> str:
        href, lang = urljoin(page_url, match.group(1)), match.group(2)
        links[lang] = href
        return _tag(href, lang)

    html = _ALTERNATE.sub(absolute, html)
    english = links.get(DEFAULT_LANG)
    if english is None:
        return html
    if english_only:
        html = _ALTERNATE.sub('', html)
        return _CANONICAL.sub(
            f'<link rel="canonical" href="{english}">', html, count=1
        )
    if 'x-default' in links:
        return html
    end = list(_ALTERNATE.finditer(html))[-1].end()
    return html[:end] + _tag(english, 'x-default') + html[end:]
