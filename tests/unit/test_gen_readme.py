"""``scripts/gen_readme.py`` turns the docs homepages into the READMEs.

The READMEs are generated output, so a rewrite rule that misses a form
ships a broken link to GitHub that ``--check`` happily accepts.
"""

import importlib.util
from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.unit

_SPEC = importlib.util.spec_from_file_location(
    'gen_readme',
    Path(__file__).resolve().parents[2] / 'scripts' / 'gen_readme.py',
)
gen_readme = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen_readme)

# GitHub serves a README's off-site images through its camo proxy, which
# refuses anything larger than this ("Content length exceeded").
_CAMO_LIMIT = 5 * 1024 * 1024


@pytest.mark.parametrize(
    ('locale', 'expected'),
    [
        ('zh', '](docs/images/demo.gif)'),
        ('en', '](https://docs.vibe-sellers.com/images/demo.gif)'),
    ],
)
def test_markdown_image_links_follow_each_locale(locale, expected):
    out = gen_readme.generate('![Demo](images/demo.gif)\n', 'x.md', locale)
    assert expected in out


def test_raw_html_image_paths_follow_each_locale():
    # The English README is also PyPI's page, which resolves no relative
    # path; the Chinese one is shown only on GitHub.
    zh = gen_readme.generate('<img src="images/a.png" />\n', 'x.md', 'zh')
    en = gen_readme.generate('<img src="../images/a.png" />\n', 'x.md', 'en')
    assert 'src="docs/images/a.png"' in zh
    assert 'src="https://docs.vibe-sellers.com/images/a.png"' in en


def test_english_readme_has_no_relative_link():
    src = (Path(gen_readme.DOCS) / 'index.en.md').read_text(encoding='utf-8')
    out = gen_readme.generate(src, 'index.en.md', 'en')
    for attr in ('src', 'href'):
        for value in re.findall(rf'{attr}="([^"]*)"', out):
            assert value.startswith(('https://', '#')), value
    for target in re.findall(r'\]\(([^)]*)\)', out):
        assert target.startswith(('https://', '#')), target


def test_site_only_video_link_is_dropped():
    src = '<img src="images/demo.gif" />\n\n[▶ Watch](videos/demo.mp4)\n'
    assert 'videos/' not in gen_readme.generate(src, 'x.md', 'zh')


def test_user_attachment_urls_are_refused():
    src = '<img src="https://github.com/user-attachments/assets/x" />\n'
    with pytest.raises(SystemExit):
        gen_readme.generate(src, 'x.md', 'zh')


def test_committed_readmes_are_current():
    assert gen_readme.check() == 0


@pytest.mark.parametrize(
    ('source', 'locale', 'expected'),
    [
        (
            '](quickstart.md)',
            'zh',
            '](https://docs.vibe-sellers.com/quickstart/)',
        ),
        (
            '](ziniao.md#报错)',
            'zh',
            '](https://docs.vibe-sellers.com/ziniao/#报错)',
        ),
        ('](mcp.en.md)', 'en', '](https://docs.vibe-sellers.com/en/mcp/)'),
        ('](mcp.md)', 'en', '](https://docs.vibe-sellers.com/en/mcp/)'),
        ('](not-a-page.md)', 'zh', '](not-a-page.md)'),
    ],
)
def test_docs_page_links_open_on_the_site(source, locale, expected):
    out = gen_readme.generate(f'see [x]{source}\n', 'index.md', locale)
    assert expected in out


@pytest.mark.parametrize(
    ('locale', 'other_readme', 'own_site'),
    [
        ('zh', 'README_en.md', 'https://docs.vibe-sellers.com/'),
        (
            'en',
            'https://github.com/zpoint/vibe-seller/blob/main/README.md',
            'https://docs.vibe-sellers.com/en/',
        ),
    ],
)
def test_homepage_links_switch_readme_or_open_the_docs(
    locale, other_readme, own_site
):
    # The other language's homepage switches README on GitHub; the page's
    # own homepage is its docs link. Neither README links to itself.
    src = '<a href="/en/">x</a> · <a href="/">y</a> [x](/en/) [y](/)'
    out = gen_readme.generate(src, 'index.md', locale)
    self_readme = 'README.md' if locale == 'zh' else 'README_en.md'
    assert f'href="{other_readme}"' in out
    assert f'href="{own_site}"' in out
    assert f']({other_readme})' in out
    assert f']({own_site})' in out
    assert self_readme not in out.split('-->', 1)[1]


@pytest.mark.parametrize(
    ('source', 'locale', 'row'),
    [
        (
            'index.md',
            'zh',
            ('README_en.md">English', 'vibe-sellers.com/">官方文档'),
        ),
        (
            'index.en.md',
            'en',
            ('blob/main/README.md">中文', 'vibe-sellers.com/en/">Docs'),
        ),
    ],
)
def test_readme_header_row_is_other_language_and_docs(source, locale, row):
    src = (Path(gen_readme.DOCS) / source).read_text(encoding='utf-8')
    out = gen_readme.generate(src, source, locale)
    for link in row:
        assert link in out


def test_ui_labels_render_as_kbd_in_the_zh_readme():
    # The site draws 「标签」 as chips; GitHub strips the chip's class, so
    # without this the README shows bare brackets that read as prose.
    src = '1. 进入「设置 → AI」，点「添加模型」。\n'
    out = gen_readme.generate(src, 'x.md', 'zh')
    assert '<kbd>设置 › AI</kbd>' in out
    assert '<kbd>添加模型</kbd>' in out
    assert '「' not in out


def test_quoted_bold_labels_render_as_kbd_in_the_en_readme():
    out = gen_readme.generate('Click "**Add Model**".\n', 'x.md', 'en')
    assert '<kbd>Add Model</kbd>' in out


def test_headings_and_code_keep_their_brackets_in_the_readme():
    src = '## 「标题」\n\n```\n「代码」\n```\n'
    out = gen_readme.generate(src, 'x.md', 'zh')
    assert '## 「标题」' in out
    assert '「代码」' in out


@pytest.mark.parametrize('readme', ['README.md', 'README_en.md'])
def test_readme_images_exist_and_fit_the_github_proxy(readme):
    root = Path(gen_readme.DOCS).parent
    text = (root / readme).read_text(encoding='utf-8')
    sources = re.findall(r'<img\b[^>]*?\bsrc="([^"]+)"', text)
    sources += re.findall(r'!\[[^\]]*\]\(([^)\s]+)', text)
    # badges come from their own hosts; ours live in docs/images
    sources = [s for s in sources if 'img.shields.io/' not in s]
    assert sources
    for source in sources:
        name = source.removeprefix('https://docs.vibe-sellers.com/')
        image = root / 'docs' / name.removeprefix('docs/')
        assert image.parent == root / 'docs' / 'images', source
        assert image.is_file(), source
        assert image.stat().st_size <= _CAMO_LIMIT, source
