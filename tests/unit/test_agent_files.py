"""The agent file-operation rules (app/workspace/agent_files.py).

Observed in production: an agent whose only write tool replaced a file
whole rewrote a 1,700-line shared note with just its new section.
Append / edit / delete-lines change only what they name. The one
enforced rule (user decision 2026-12-02): a system file is never left
empty by an agent; a whole-file write is otherwise not refused.
"""

import pytest

from app.workspace import agent_files as af

pytestmark = pytest.mark.unit

NOTES = '# Notes\n\n## Gotchas\n\nmargin: 40\n'


class TestSystemFiles:
    @pytest.mark.parametrize(
        'path',
        [
            'knowledge/notes.md',
            'knowledge/CATALOG.md',
            'stores/acme/notes.md',
            'stores/acme/STORE.md',
            'stores/acme/CATALOG.md',
            'stores/acme/logistics.md',
            'stores/acme/metadata.json',
            'stores/acme/browser-routing.md',
            './stores/acme/notes.md',
            'stores//acme/notes.md',
        ],
    )
    def test_system_files(self, path):
        assert af.is_system_file(path)

    @pytest.mark.parametrize(
        'path',
        [
            'knowledge/skill-editing.md',
            'stores/acme/seller-info.md',
            'store-data/acme/notes.md',
            'knowledge/project/common/amazon-sites.md',
            'stores/acme/sub/notes.md',
        ],
    )
    def test_other_files(self, path):
        assert not af.is_system_file(path)


class TestCanonical:
    def test_every_spelling_is_the_same_file(self, tmp_path):
        (tmp_path / 'stores' / 'acme').mkdir(parents=True)
        for spelling in (
            'stores/acme/notes.md',
            './stores/acme/notes.md',
            'stores//acme/notes.md',
            str(tmp_path / 'stores' / 'acme' / 'notes.md'),
        ):
            assert af.canonical(tmp_path, spelling) == 'stores/acme/notes.md', (
                spelling
            )


class TestEmpty:
    @pytest.mark.parametrize('content', ['', '\n', '   \n\n'])
    def test_a_system_file_is_never_emptied(self, content):
        err = af.empty_error('stores/acme/notes.md', content)
        assert err and 'never deleted or emptied' in err

    def test_other_files_may_be_emptied(self):
        assert af.empty_error('stores/acme/scratch.md', '') is None

    def test_a_system_file_with_content_is_fine(self):
        assert af.empty_error('knowledge/notes.md', 'x\n') is None


class TestAppend:
    def test_appends_on_a_line_of_its_own(self):
        assert af.appended('a\nb', 'c') == 'a\nb\nc\n'
        assert af.appended('a\n', 'c\n') == 'a\nc\n'

    def test_creates_from_nothing(self):
        assert af.appended(None, 'first') == 'first\n'

    def test_what_was_there_is_kept_whole(self):
        assert af.appended(NOTES, '### New\nx').startswith(NOTES)


class TestEdit:
    def test_replaces_the_one_match(self):
        out = af.edited(
            'stores/acme/notes.md', NOTES, 'margin: 40', 'margin: 35', False
        )
        assert out == NOTES.replace('margin: 40', 'margin: 35')

    def test_no_match_says_so(self):
        with pytest.raises(ValueError, match='not in'):
            af.edited('p', NOTES, 'margin: 99', 'x', False)

    def test_many_matches_need_replace_all(self):
        text = 'x: 1\nx: 1\n'
        with pytest.raises(ValueError, match='appears 2 times'):
            af.edited('p', text, 'x: 1', 'x: 2', False)
        assert af.edited('p', text, 'x: 1', 'x: 2', True) == 'x: 2\nx: 2\n'

    def test_an_empty_old_string_points_to_append(self):
        with pytest.raises(ValueError, match='append'):
            af.edited('p', NOTES, '', 'x', False)


class TestLineCount:
    @pytest.mark.parametrize(
        ('text', 'n'),
        [('', 0), ('a', 1), ('a\n', 1), ('a\nb\n', 2), ('a\n\n', 2)],
    )
    def test_as_a_reader_numbers_them(self, text, n):
        assert af.line_count(text) == n
