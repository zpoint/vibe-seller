"""Doc-review's inline comments name the file line the model chose.

GitHub refuses a whole review (422) when one comment points outside the
diff. The comments used to be sent as diff ``position``s counted one
too high, so a comment on a file's last diff line pointed past it.
They are now sent as the real line on the RIGHT side, and only for a
line the diff shows.
"""

from pathlib import Path
import sys

import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / '.github' / 'scripts')
)
import doc_review  # noqa: E402  pylint: disable=wrong-import-position

pytestmark = pytest.mark.unit

# One file: lines 10-12 are context, an added line 13, then context 14.
DIFF = '\n'.join([
    'diff --git a/docs/a.md b/docs/a.md',
    'index 1111111..2222222 100644',
    '--- a/docs/a.md',
    '+++ b/docs/a.md',
    '@@ -10,4 +10,5 @@',
    ' ten',
    ' eleven',
    ' twelve',
    '+thirteen (new)',
    ' fourteen',
])


def _line_map():
    return doc_review.build_line_to_position_map(doc_review.parse_diff(DIFF))


def test_a_comment_names_its_real_line_on_the_right_side():
    got = doc_review.review_comments(
        [{'file': 'docs/a.md', 'line': 13, 'body': ' Document this. '}],
        _line_map(),
    )
    assert got == [
        {
            'path': 'docs/a.md',
            'line': 13,
            'side': 'RIGHT',
            'body': 'Document this.',
        }
    ]
    assert 'position' not in got[0]


def test_the_last_line_of_a_file_diff_is_still_in_the_diff():
    """The case GitHub refused: a comment on the file's last diff line."""
    got = doc_review.review_comments(
        [{'file': 'docs/a.md', 'line': 14, 'body': 'Last line.'}],
        _line_map(),
    )
    assert [c['line'] for c in got] == [14]


@pytest.mark.parametrize(
    'comment',
    [
        {'file': 'docs/a.md', 'line': 9, 'body': 'above the hunk'},
        {'file': 'docs/a.md', 'line': 15, 'body': 'below the hunk'},
        {'file': 'docs/other.md', 'line': 13, 'body': 'not in the diff'},
        {'file': 'docs/a.md', 'line': 13, 'body': ''},
    ],
)
def test_a_comment_the_diff_cannot_take_is_skipped(comment):
    assert doc_review.review_comments([comment], _line_map()) == []
