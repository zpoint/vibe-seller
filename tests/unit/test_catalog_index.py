"""``catalog_index``: after a catalog run the index names exactly the
tier's files — dangling rows dropped, missing files added (copied from
the upper tier when it has the row), the writer's own rows untouched."""

import pytest

from app.workspace.catalog_index import drift, reconcile

pytestmark = pytest.mark.unit

H = '| File | Relevance | Summary |\n|---|---|---|\n'


def _tree(root):
    (root / 'knowledge' / 'project' / 'common').mkdir(parents=True)
    (root / 'knowledge' / 'project' / 'CATALOG.md').write_text(
        H + '| common/sites.md | amazon | Seller Central URLs |\n',
        encoding='utf-8',
    )
    (root / 'knowledge' / 'project' / 'common' / 'sites.md').write_text(
        'x', encoding='utf-8'
    )
    (root / 'knowledge' / 'amazon-reports.md').write_text(
        '# Amazon report timing\n\nFee reports publish two months later.\n',
        encoding='utf-8',
    )
    shop = root / 'stores' / 'acme'
    shop.mkdir(parents=True)
    (shop / 'notes.md').write_text(
        '# Rules\n\nacos_no_lower: 20 and more words\n', encoding='utf-8'
    )
    (shop / 'metadata.json').write_text('{}', encoding='utf-8')


def test_a_whole_index_is_left_as_written(tmp_path):
    _tree(tmp_path)
    l2 = (
        '# Global catalog\n\n'
        + H
        + '| knowledge/project/common/sites.md | amazon | Seller Central URLs |\n'
        + '| knowledge/amazon-reports.md | amazon | Report timing |\n'
    )
    (tmp_path / 'knowledge' / 'CATALOG.md').write_text(l2, encoding='utf-8')
    assert drift(tmp_path, None) == ([], [])
    assert reconcile(tmp_path, None) == ([], [])
    assert (tmp_path / 'knowledge' / 'CATALOG.md').read_text(
        encoding='utf-8'
    ) == l2


def test_missing_files_are_added_and_dangling_rows_dropped(tmp_path):
    _tree(tmp_path)
    (tmp_path / 'knowledge' / 'CATALOG.md').write_text(
        '# Global catalog\n\n'
        + H
        + '| knowledge/gone.md | noon | A file the tidy deleted |\n',
        encoding='utf-8',
    )
    added, dropped = reconcile(tmp_path, None)
    assert dropped == ['knowledge/gone.md']
    assert added == [
        'knowledge/amazon-reports.md',
        'knowledge/project/common/sites.md',
    ]
    text = (tmp_path / 'knowledge' / 'CATALOG.md').read_text(encoding='utf-8')
    assert text.startswith('# Global catalog\n\n| File |')
    # Copied verbatim from L1; a new file summarised by its heading.
    assert (
        '| knowledge/project/common/sites.md | amazon | Seller Central URLs |'
        in text
    )
    assert '| knowledge/amazon-reports.md |  | Amazon report timing |' in text
    assert drift(tmp_path, None) == ([], [])


def test_a_store_index_carries_the_shared_rows(tmp_path):
    _tree(tmp_path)
    (tmp_path / 'knowledge' / 'CATALOG.md').write_text(
        H + '| knowledge/amazon-reports.md | amazon | Report timing |\n',
        encoding='utf-8',
    )
    (tmp_path / 'stores' / 'acme' / 'CATALOG.md').write_text(
        H, encoding='utf-8'
    )
    added, _ = reconcile(tmp_path, 'acme')
    assert added == ['knowledge/amazon-reports.md', 'stores/acme/notes.md']
    text = (tmp_path / 'stores' / 'acme' / 'CATALOG.md').read_text(
        encoding='utf-8'
    )
    assert '| knowledge/amazon-reports.md | amazon | Report timing |' in text
    assert 'metadata.json' not in text  # machine files never get a row


def test_a_reconciled_store_index_keeps_the_shared_rows_in_front(
    tmp_path,
):
    """A row the shared catalog gained AFTER this store's catalog was
    written lands in the front section, not after the store's own
    rows.

    The store catalog's shape is the assembly's contract (the L2 rows
    verbatim in front, then the store's own rows —
    ``catalog_validation.assemble_store_catalog``), and a reconcile
    must not break it: observed live, a reorg run appends a
    correction file mid-fanout, the shared catalog gains its row, and
    every store the reconcile fixes afterwards would carry it after
    its own rows until the next full sync."""
    _tree(tmp_path)
    # The shared catalog as it stands NOW: a correction file the store
    # run appended after this store's catalog was written.
    (tmp_path / 'knowledge' / 'skills').mkdir()
    (tmp_path / 'knowledge' / 'skills' / 'review-collect.md').write_text(
        '# review-collect — a correction\n', encoding='utf-8'
    )
    (tmp_path / 'knowledge' / 'CATALOG.md').write_text(
        H
        + '| knowledge/amazon-reports.md | amazon | Report timing |\n'
        + '| knowledge/skills/review-collect.md |  | A correction |\n',
        encoding='utf-8',
    )
    (tmp_path / 'stores' / 'acme' / 'CATALOG.md').write_text(
        H + '| stores/acme/notes.md |  | Rules |\n',
        encoding='utf-8',
    )
    added, _ = reconcile(tmp_path, 'acme')
    assert added == [
        'knowledge/amazon-reports.md',
        'knowledge/skills/review-collect.md',
    ]
    text = (tmp_path / 'stores' / 'acme' / 'CATALOG.md').read_text(
        encoding='utf-8'
    )
    assert '| knowledge/skills/review-collect.md |  | A correction |' in text
    # The gained row sits in the shared section — in front of every
    # one of the store's own rows, verbatim from the shared catalog.
    assert text.index('knowledge/skills/review-collect.md') < text.index(
        'stores/acme/notes.md'
    )
    assert text.index('knowledge/amazon-reports.md') < text.index(
        'stores/acme/notes.md'
    )


def test_an_unreadable_catalog_is_left_to_the_next_sync(tmp_path):
    _tree(tmp_path)
    (tmp_path / 'knowledge' / 'CATALOG.md').write_text(
        'not a table\n', encoding='utf-8'
    )
    assert reconcile(tmp_path, None) == ([], [])
