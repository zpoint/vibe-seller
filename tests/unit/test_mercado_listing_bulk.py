"""The Mercado bulk spreadsheet script reads the template's own rules."""

import json
from pathlib import Path
import subprocess
import sys

import openpyxl
from openpyxl.worksheet.datavalidation import DataValidation
import pytest

pytestmark = pytest.mark.unit

SCRIPT = (
    Path(__file__).parents[2]
    / 'app/skills_v2/mercado-listing/scripts/listing_bulk.py'
)
HEADERS = [
    ('ML catalog code', None),
    (
        'Title: include product, brand, model and highlight its main '
        'characteristics* \n(*Required)',
        None,
    ),
    ('SKU', None),
    ('Varies by: Color* \n(*Required)', None),
    ('Photos* \n(*Required)', None),
    ('Universal product code* \n(*Required)', None),
    ('Mexico', 'Listing price in US$'),
    (None, 'Listing type'),
    ('Mexico', 'Net proceeds in US$'),
    (None, 'Listing type'),
    ('BUYBOX_FORMULA', None),
]
GOOD = {
    'Title': 'Acme Widget 006 Spatula',
    'Varies by: Color': 'Black',
    'Photos': 'https://example.com/a.jpg',
    'Universal product code': '4006381333931',
    'Mexico / Net proceeds in US$': 12.5,
    'Mexico / Listing type (2)': 'Classic',
}


def template(path, *, returned=False):
    """A spreadsheet shaped like Mercado's; ``returned`` adds Errors."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = 'Spatulas'
    shift = 1 if returned else 0
    if returned:
        ws['A3'] = 'Errors'
        ws['A8'] = 'Please check all the required fields'
    for index, (head, sub) in enumerate(HEADERS, start=1 + shift):
        ws.cell(3, index).value = head
        ws.cell(4, index).value = sub
    letter = openpyxl.utils.get_column_letter
    ws.cell(5, 6 + shift).value = 'It can be an EAN, UPC or other GTIN.'
    extra = book.create_sheet('extra info')
    extra.sheet_state = 'veryHidden'
    extra.append(['Classic', 'Premium'])
    full, net = letter(7 + shift), letter(9 + shift)
    for here, other in ((full, net), (net, full)):
        rule = DataValidation(
            type='custom',
            formula1=f'AND(ISNUMBER(${here}8),NOT(ISNUMBER(${other}8)))',
            showErrorMessage=True,
        )
        rule.add(f'{here}8:{here}100')
        ws.add_data_validation(rule)
    for index in (8 + shift, 10 + shift):
        rule = DataValidation(
            type='list',
            formula1="'extra info'!$A$1:$B$1",
            showErrorMessage=True,
        )
        rule.add(f'{letter(index)}8:{letter(index)}100')
        ws.add_data_validation(rule)
    book.save(path)
    return path


def run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )


def fill(tmp_path, row, *, returned=False):
    spec = tmp_path / 'spec.json'
    spec.write_text(
        json.dumps({'sheet': 'Spatulas', 'rows': [row]}), encoding='utf-8'
    )
    source = template(tmp_path / 'in.xlsx', returned=returned)
    out = tmp_path / 'out.xlsx'
    return run('fill', source, '--spec', spec, '--out', out), out


@pytest.mark.parametrize('returned', [False, True])
def test_same_spec_fills_a_fresh_and_a_returned_sheet(tmp_path, returned):
    result, out = fill(tmp_path, GOOD, returned=returned)
    assert result.returncode == 0, result.stderr
    ws = openpyxl.load_workbook(out)['Spatulas']
    shift = 1 if returned else 0
    assert ws.cell(8, 2 + shift).value == GOOD['Title']
    assert ws.cell(8, 9 + shift).value == 12.5
    assert ws.cell(8, 10 + shift).value == 'Classic'


@pytest.mark.parametrize(
    ('change', 'reason'),
    [
        ({'Universal product code': ''}, 'required'),
        ({'Universal product code': '4006381333932'}, 'not a valid GTIN'),
        ({'Title': 'x' * 61}, 'over 60'),
        ({'Mexico / Listing type (2)': 'Gold'}, 'is not one of'),
        ({'Mexico / Listing price in US$': 20}, 'cannot share a row'),
        ({'Mexico / Net proceeds in US$': None}, 'at least one price'),
        ({'Colour': 'Black'}, 'no such column'),
    ],
)
def test_a_row_mercado_would_refuse_is_not_saved(tmp_path, change, reason):
    result, out = fill(tmp_path, GOOD | change)
    assert result.returncode != 0
    assert reason in result.stderr
    assert not out.exists()


def test_errors_prints_what_mercado_said(tmp_path):
    source = template(tmp_path / 'in.xlsx', returned=True)
    result = run('errors', source)
    assert 'row 8' in result.stdout
    assert 'check all the required fields' in result.stdout


def test_a_returned_sheet_keeps_nothing_of_the_last_upload(tmp_path):
    source = template(tmp_path / 'in.xlsx', returned=True)
    book = openpyxl.load_workbook(source)
    ws = book['Spatulas']
    for number in (8, 9, 10):
        ws.cell(number, 3).value = f'Old product {number}'
        ws.cell(number, 4).value = f'OLD-{number}'
        ws.cell(number, 8).value = 99
    ws.cell(11, 9).value = 'Classic'
    book.save(source)
    spec = tmp_path / 'spec.json'
    spec.write_text(
        json.dumps({'sheet': 'Spatulas', 'rows': [GOOD]}), encoding='utf-8'
    )
    out = tmp_path / 'out.xlsx'
    result = run('fill', source, '--spec', spec, '--out', out)
    assert result.returncode == 0, result.stderr
    ws = openpyxl.load_workbook(out)['Spatulas']
    assert ws.cell(8, 1).value is None
    assert ws.cell(8, 3).value == GOOD['Title']
    assert ws.cell(8, 4).value is None
    assert ws.cell(8, 8).value is None
    assert [ws.cell(n, 3).value for n in (9, 10)] == [None, None]
    assert ws.cell(9, 9).value == 'Classic'


def refill(tmp_path, rows, prepare):
    """Fill a returned sheet that ``prepare`` has put leftovers in."""
    source = template(tmp_path / 'in.xlsx', returned=True)
    book = openpyxl.load_workbook(source)
    prepare(book['Spatulas'])
    book.save(source)
    spec = tmp_path / 'spec.json'
    spec.write_text(
        json.dumps({'sheet': 'Spatulas', 'rows': rows}), encoding='utf-8'
    )
    out = tmp_path / 'out.xlsx'
    result = run('fill', source, '--spec', spec, '--out', out)
    assert result.returncode == 0, result.stderr
    return openpyxl.load_workbook(out)['Spatulas']


def test_a_leftover_row_without_a_title_is_emptied(tmp_path):
    def prepare(ws):
        ws.cell(9, 4).value = 'OLD-SKU'
        ws.cell(9, 8).value = 99

    ws = refill(tmp_path, [GOOD], prepare)
    assert [ws.cell(n, 4).value for n in (8, 9)] == [None, None]
    assert [ws.cell(n, 8).value for n in (8, 9)] == [None, None]


def test_an_empty_list_clears_a_tab_with_nothing_to_retry(tmp_path):
    def prepare(ws):
        ws.cell(8, 3).value = 'Old product'

    ws = refill(tmp_path, [], prepare)
    assert (ws.cell(8, 1).value, ws.cell(8, 3).value) == (None, None)


def test_a_restored_formula_points_at_its_own_row(tmp_path):
    def prepare(ws):
        ws.cell(9, 4).value = '=LEN(C9)'

    ws = refill(tmp_path, [GOOD], prepare)
    assert ws.cell(8, 4).value == '=LEN(C8)'


def test_a_blank_optional_cell_is_allowed(tmp_path):
    result, _ = fill(
        tmp_path,
        GOOD | {'Mexico / Listing price in US$': None, 'SKU': ''},
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('price', [0, -3, True, '12'])
def test_a_price_must_be_a_positive_number(tmp_path, price):
    result, _ = fill(tmp_path, GOOD | {'Mexico / Net proceeds in US$': price})
    assert 'above 0' in result.stderr


def test_text_that_looks_like_a_formula_stays_text(tmp_path):
    result, out = fill(tmp_path, GOOD | {'SKU': '=1+1'})
    assert result.returncode == 0, result.stderr
    cell = openpyxl.load_workbook(out)['Spatulas'].cell(8, 3)
    assert (cell.value, cell.data_type) == ('=1+1', 's')
