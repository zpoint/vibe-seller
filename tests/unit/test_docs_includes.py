"""Unit tests for docs includes (docs_includes.py).

One section can appear on several docs pages — the Ziniao error entries
are on the Ziniao setup guide and on the FAQ page about Ziniao errors —
while its text is written once in ``docs/_includes/``.
"""

from pathlib import Path

import pytest

from docs_includes import expand_includes

DOCS = Path(__file__).resolve().parents[2] / 'docs'


@pytest.mark.unit
def test_include_line_is_replaced_by_the_file(tmp_path):
    (tmp_path / 'part.md').write_text('第一行\n\n第二行\n', encoding='utf-8')
    src = '# 页面\n\n<!-- include part.md -->\n\n结尾\n'
    assert expand_includes(src, tmp_path) == (
        '# 页面\n\n第一行\n\n第二行\n\n结尾\n'
    )


@pytest.mark.unit
def test_directive_inside_a_sentence_is_left_alone(tmp_path):
    (tmp_path / 'part.md').write_text('x', encoding='utf-8')
    src = '写 `<!-- include part.md -->` 就能引用。'
    assert expand_includes(src, tmp_path) == src


@pytest.mark.unit
def test_missing_include_fails_the_build(tmp_path):
    with pytest.raises(FileNotFoundError):
        expand_includes('<!-- include nope.md -->', tmp_path)


@pytest.mark.unit
@pytest.mark.parametrize(
    ('pages', 'anchor'),
    [
        (('ziniao.md', 'faq-ziniao.md'), 'id="报错无权限通过-webdriver-登录"'),
        (
            ('ziniao.en.md', 'faq-ziniao.en.md'),
            'id="无权限通过-webdriver-登录-when-binding-a-store"',
        ),
    ],
)
def test_ziniao_errors_show_in_full_on_both_pages(pages, anchor):
    expanded = [
        expand_includes((DOCS / page).read_text(encoding='utf-8'))
        for page in pages
    ]
    for page, text in zip(pages, expanded):
        assert anchor in text, f'{page} does not show the Ziniao errors'
        assert '<!-- include' not in text
