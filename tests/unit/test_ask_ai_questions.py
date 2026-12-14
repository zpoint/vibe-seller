"""The docs site's per-page Ask AI starter questions stay sound.

``docs/ask-ai/questions.json`` (copied verbatim into the built site;
``docs/javascripts/ask-ai.js`` fetches it same-origin) holds one
question list per SET and a page→set map. The file is edited directly
on main, so every edit must keep it valid: the shape, the anchors
(reusing the test_docs_links slug logic — a renamed docs heading must
fail here, not send a reader to the top of a page), and the mapped
pages (a mapping to a page that no longer exists is dead weight the
JS silently falls back from).
"""

import json
from pathlib import Path

import pytest

from tests.unit.test_docs_links import _anchors, _source

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_DATA = _ROOT / 'docs' / 'ask-ai' / 'questions.json'

QUESTIONS_PER_SET = 4
MAX_TEXT_LEN = 200


@pytest.fixture(scope='module')
def data() -> dict:
    return json.loads(_DATA.read_text(encoding='utf-8'))


def test_shape(data) -> None:
    assert data['version'] == 1
    sets = data['sets']
    pages = data['pages']
    assert isinstance(sets, dict) and sets
    assert isinstance(pages, dict)
    for name, questions in sets.items():
        assert len(questions) == QUESTIONS_PER_SET, name
        for item in questions:
            assert set(item) == {'q', 'anchor'}, (name, item)
            for lang in ('zh', 'en'):
                text = item['q'][lang].strip()
                assert text and len(text) <= MAX_TEXT_LEN, (name, lang)
                assert isinstance(item['anchor'][lang], str)


def test_no_duplicate_question_within_a_set(data) -> None:
    for name, questions in data['sets'].items():
        for lang in ('zh', 'en'):
            texts = [item['q'][lang] for item in questions]
            assert len(texts) == len(set(texts)), (name, lang)


def test_every_mapped_page_exists(data) -> None:
    for slug in data['pages']:
        assert (_ROOT / 'docs' / f'{slug}.md').exists(), slug


def test_every_mapped_set_exists(data) -> None:
    for slug, set_name in data['pages'].items():
        assert set_name in data['sets'], (slug, set_name)


def test_every_anchor_resolves(data) -> None:
    """Both languages of every question land on a section that exists
    (the same check the app's docs links get in test_docs_links)."""
    broken = []
    for name, questions in data['sets'].items():
        for item in questions:
            for lang in ('zh', 'en'):
                url = item['anchor'][lang]
                page, anchor = _source(url)
                if not page.exists():
                    broken.append(f'{name}.{lang}: no page for {url}')
                elif anchor and anchor not in _anchors(page):
                    broken.append(f'{name}.{lang}: no anchor for {url}')
    assert not broken, '\n'.join(broken)


def test_beginner_set_is_the_user_picked_four_in_order(data) -> None:
    """The beginner set (index/quickstart/concepts and the fallback for
    every unmapped page): exactly these four questions, in this order."""
    assert [item['q']['zh'] for item in data['sets']['beginner']] == [
        '支持哪些平台？',
        '支持多店铺同时操作吗？',
        '这个软件是免费的吗？',
        '如何绑定亚马逊 Ads API？和没绑定有什么区别？',
    ]
    assert [item['q']['en'] for item in data['sets']['beginner']] == [
        'Which platforms are supported?',
        'Can it operate multiple stores at the same time?',
        'How much does it cost?',
        'How do I connect the Amazon Ads API, and what difference does it '
        'make?',
    ]


def test_task_set_order_is_the_user_reviewed_one(data) -> None:
    """Round-2/3 review: 补充信息 first, then 继续还是重试."""
    first_two = [item['q']['zh'] for item in data['sets']['task'][:2]]
    assert first_two == [
        '任务跑到一半，我能再补充点什么吗？',
        '任务失败了，点「继续」还是「重试」？',
    ]


def test_the_index_page_maps_to_the_beginner_set(data) -> None:
    # ask-ai.js derives '' and '/' as the 'index' key; 'beginner' is also
    # its fallback for every unmapped page.
    assert data['pages']['index'] == 'beginner'
