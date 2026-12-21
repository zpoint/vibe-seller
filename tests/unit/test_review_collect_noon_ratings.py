"""noon ratings are global per product id (live-checked 2026-12-21).

The shared review-collect rating rule used to say noon might not share
ratings across countries or variants; the live storefront contradicts
that. The skill and the noon quickref must carry the global rule.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SKILL = (
    Path(__file__).resolve().parents[2] / 'app' / 'skills_v2' / 'review-collect'
)


def test_noon_ratings_are_global_per_product_id():
    skill = (_SKILL / 'SKILL.md').read_text(encoding='utf-8')
    quickref = (_SKILL / 'references' / 'collect-quickref.md').read_text(
        encoding='utf-8'
    )
    assert 'Whether noon shares ratings' not in skill
    assert 'global per product id' in skill
    assert 'global per product id' in quickref
    assert 'no pool of its own' in skill
