"""The upload notice states the facts the server has about the file."""

import pytest

from app.chat_channels.conversation import file_facts, upload_line

pytestmark = pytest.mark.unit

CSV = b'product,units,price\nwidget-006,40,2\nwidget-008,37,9\n'


def test_csv_facts_are_size_and_column_names():
    assert file_facts('units.csv', CSV) == (
        f'{len(CSV)} bytes; columns: product, units, price'
    )


def test_text_facts_are_size_and_first_line():
    data = b'repeat after me\nsecond line\n'
    assert file_facts('notes.txt', data) == (
        f'{len(data)} bytes; first line: repeat after me'
    )


def test_headerless_csv_facts_give_its_first_line():
    data = b'widget-006,40,2\nwidget-008,37,9\n'
    assert file_facts('units.csv', data) == (
        f'{len(data)} bytes; first line: widget-006,40,2'
    )


def test_binary_facts_are_the_size_only():
    data = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
    assert file_facts('photo.png', data) == f'{len(data)} bytes'


def test_the_notice_line_carries_the_facts():
    line = upload_line('units.csv', 'abc123', CSV, new=True)
    assert line.startswith('- units.csv: abc123 (new: the user uploaded it')
    assert line.endswith(f'; {len(CSV)} bytes; columns: product, units, price)')
    again = upload_line('units.csv', 'abc123', CSV, new=False)
    assert again == (
        f'- units.csv: abc123 ({len(CSV)} bytes; '
        'columns: product, units, price)'
    )
