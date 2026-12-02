"""Show one docs section on several pages: ``<!-- include NAME.md -->``.

Some content belongs on more than one page — the Ziniao error entries
are part of the Ziniao setup guide and also the FAQ page about Ziniao
errors. Written twice, the copies drift apart; so the text lives once in
``docs/_includes/`` and each page that shows it has a line of its own::

    <!-- include ziniao-errors.md -->

``expand_includes`` replaces that line with the file's text. It runs
first in ``docs_hooks.on_page_markdown``, so the included text goes
through the same site passes (line joining, chips, prompts) as the page
around it, and ``tests/unit/test_docs_links.py`` expands pages the same
way before collecting their anchors. GitHub shows the directive as an
HTML comment, i.e. nothing. ``docs/_includes/`` is excluded from the
site build (``exclude_docs``), so an include is never a page of its own.

Links inside an included file are resolved from the page that includes
it: a link to another part of the including page must name that page
(``ziniao.md#…``), so it works from every page the text appears on.
"""

from __future__ import annotations

from pathlib import Path
import re

INCLUDE_DIR = Path(__file__).resolve().parent / 'docs' / '_includes'

# A line that is exactly the directive; the name is a plain file name.
_DIRECTIVE = re.compile(r'^<!-- include ([\w.-]+\.md) -->[ \t]*$', re.M)


def expand_includes(markdown: str, include_dir: Path = INCLUDE_DIR) -> str:
    """Replace each include line with that file's text.

    A missing file raises ``FileNotFoundError``: a page must never ship
    with a silently empty section.
    """

    def text_of(match: re.Match[str]) -> str:
        path = include_dir / match.group(1)
        return path.read_text(encoding='utf-8').rstrip('\n')

    return _DIRECTIVE.sub(text_of, markdown)
