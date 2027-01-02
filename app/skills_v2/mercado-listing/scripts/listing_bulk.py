"""Inspect and fill a Mercado Libre Global Selling bulk spreadsheet.

inspect TEMPLATE.xlsx                     columns, rules, allowed values
fill TEMPLATE.xlsx --spec S.json --out O  write rows, validate, save
errors RETURNED.xlsx                      what Mercado said about each row

Columns are named by the template's own headers, so the script works in
whatever language the spreadsheet was downloaded in. The spec is
``{"sheet": "<tab>", "rows": [{"<column name>": value, ...}]}``; take the
names from ``inspect``. It is the whole content of that tab: ``fill``
empties the product rows already there before writing.
"""

import argparse
import json
import re
import sys

import openpyxl
from openpyxl.formula.translate import Translator
from openpyxl.utils import (
    column_index_from_string,
    get_column_letter,
    range_boundaries,
)

HEADER_ROW = 3
SUBHEADER_ROW = 4
HELP_ROW = 5
FIRST_DATA_ROW = 8
TITLE_MAX = 60
NAME_MAX = 45
SYSTEM_COLUMNS = {'BUYBOX_FORMULA', 'HIDDEN_PICTURES'}


def clean(text) -> str:
    """A header without its required marker, language tag or newlines."""
    head = re.split(r'[*＊\n]', str(text or ''))[0].replace('：', ':')
    name, _, rest = head.partition(':')
    # "Title: <long instructions>" vs "Varies by: <attribute>".
    head = name if len(rest) > NAME_MAX else head
    return re.sub(r'\s+', ' ', head).strip()


def required(text) -> bool:
    return bool(re.search(r'[*＊]', str(text or '')))


def blank(value) -> bool:
    return value is None or not str(value).strip()


def gtin_ok(code: str) -> bool:
    """Whether a GTIN-8/12/13/14 has a correct check digit."""
    if not re.fullmatch(r'\d{8}|\d{12,14}', code):
        return False
    body = [int(d) for d in reversed(code[:-1])]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(body))
    return (10 - total % 10) % 10 == int(code[-1])


class Column:
    """One template column: its name, whether required, its choices."""

    def __init__(self, index, name, required, system):
        self.index = index
        self.name = name
        self.required = required
        self.system = system
        self.choices = []
        self.strict = False
        self.gtin = False
        self.price = False
        self.excludes = set()


def title_index(ws):
    """The title column: the first required one.

    It is B in a fresh template and C in a returned one, which has an
    errors column in front.
    """
    for index in range(1, 5):
        if required(ws.cell(HEADER_ROW, index).value):
            return index
    return None


def category_sheets(book):
    return [
        ws for ws in book if ws.sheet_state == 'visible' and title_index(ws)
    ]


def list_choices(book, formula):
    match = re.fullmatch(r"'?([^'!]+)'?!(.+)", str(formula or ''))
    if not match or match.group(1) not in book.sheetnames:
        return []
    c1, r1, c2, r2 = range_boundaries(match.group(2).replace('$', ''))
    rows = book[match.group(1)].iter_rows(r1, r2, c1, c2, values_only=True)
    return [str(v) for row in rows for v in row if v is not None]


def read_columns(book, ws):
    """Every column of a category tab, keyed by a unique name."""
    columns, parent = {}, ''
    for index in range(1, ws.max_column + 1):
        raw = ws.cell(HEADER_ROW, index).value
        sub = clean(ws.cell(SUBHEADER_ROW, index).value)
        parent = clean(raw) if raw else parent
        if not parent or (not raw and not sub):
            continue
        name = f'{parent} / {sub}' if sub else parent
        base, count = name, 2
        while name in columns:
            name, count = f'{base} ({count})', count + 1
        column = Column(index, name, required(raw), parent in SYSTEM_COLUMNS)
        column.gtin = 'GTIN' in str(ws.cell(HELP_ROW, index).value or '')
        columns[name] = column
    by_index = {c.index: c for c in columns.values()}
    for rule in ws.data_validations.dataValidation:
        for area in rule.sqref.ranges:
            column = by_index.get(area.min_col)
            if column is None:
                continue
            if rule.type == 'list':
                column.choices = list_choices(book, rule.formula1)
                column.strict = bool(rule.showErrorMessage)
            if rule.type == 'custom' and 'ISNUMBER' in str(rule.formula1):
                column.price = True
                column.excludes |= {
                    column_index_from_string(letters)
                    for letters in re.findall(
                        r'NOT\(ISNUMBER\(\$([A-Z]+)', str(rule.formula1)
                    )
                }
    return columns


def check_row(number, row, columns):
    """Problems Mercado would reject, each naming its row and column."""
    problems = []

    def bad(name, why):
        problems.append(f'row {number}: {name}: {why}')

    ordered = sorted(columns.values(), key=lambda c: c.index)
    first = next(i for i, c in enumerate(ordered) if c.required)
    catalog, title = ordered[first - 1].name, ordered[first].name
    for name, value in row.items():
        column = columns.get(name)
        if column is None:
            bad(name, 'no such column; run inspect for the names')
        elif column.system:
            bad(name, 'filled by the spreadsheet itself')
        elif blank(value):
            continue
        elif column.choices and str(value) not in column.choices:
            if column.strict:
                bad(name, f'{value!r} is not one of {column.choices}')
            else:
                print(f'note: {name}: {value!r} is a custom value')
        elif column.price and (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or value <= 0
        ):
            bad(name, 'must be a number above 0, in US dollars')
    if len(str(row.get(title, ''))) > TITLE_MAX:
        bad(title, f'over {TITLE_MAX} characters')
    if blank(row.get(catalog)):
        for column in ordered:
            if column.required and blank(row.get(column.name)):
                bad(column.name, 'required')
    prices = [c for c in ordered if c.price]
    filled = [c for c in prices if not blank(row.get(c.name))]
    if not filled:
        bad(' or '.join(c.name for c in prices), 'set at least one price')
    for column in filled:
        clash = [c.name for c in filled if c.index in column.excludes]
        if clash and column.index < min(column.excludes):
            bad(
                column.name,
                f'cannot share a row with {clash}: Full and '
                'direct-to-consumer are separate listings, one row each',
            )
    for column in ordered:
        code = str(row.get(column.name) or '')
        if column.gtin and code and not gtin_ok(code):
            bad(column.name, 'not a valid GTIN (8/12/13/14, check digit)')
    return problems


def pick_sheet(book, wanted):
    sheets = category_sheets(book)
    for ws in sheets:
        if wanted in (None, ws.title) and (wanted or len(sheets) == 1):
            return ws
    sys.exit(f'name one tab in "sheet": {[ws.title for ws in sheets]}')


def used(ws, number, columns):
    """Whether a row holds anything besides formulas and default choices."""
    if not blank(ws.cell(number, 1).value):
        return True
    for column in columns.values():
        value = ws.cell(number, column.index).value
        if column.system or blank(value) or str(value).startswith('='):
            continue
        if str(value) not in column.choices:
            return True
    return False


def empty_products(ws, columns, count):
    """Reset used product rows, and the ``count`` rows to be written.

    A returned spreadsheet still holds every row of the last upload. Each
    is put back to what an unused row contains: the sheet's own formulas
    and default choices.
    """
    last = max(
        (
            number
            for number in range(FIRST_DATA_ROW, ws.max_row + 1)
            if used(ws, number, columns)
        ),
        default=FIRST_DATA_ROW - 1,
    )
    last = max(last, FIRST_DATA_ROW + count - 1)
    for index in {1, *(c.index for c in columns.values())}:
        source = ws.cell(last + 1, index)
        default = source.value
        for number in range(FIRST_DATA_ROW, last + 1):
            cell = ws.cell(number, index)
            cell.value = default
            if source.data_type == 'f' and isinstance(default, str):
                move = Translator(default, origin=source.coordinate)
                cell.value = move.translate_formula(cell.coordinate)


def inspect(args):
    book = openpyxl.load_workbook(args.template)
    if not category_sheets(book):
        sys.exit('no category tab with required columns in this file')
    for ws in category_sheets(book):
        print(f'\n## {ws.title}  ({ws.cell(1, 1).value})')
        for column in read_columns(book, ws).values():
            if column.system:
                continue
            mark = '*' if column.required else ' '
            line = f'{get_column_letter(column.index):>3} {mark} {column.name}'
            if column.gtin:
                line += '  [barcode, check digit verified]'
            if column.choices:
                kind = 'one of' if column.strict else 'e.g.'
                line += f'  [{kind}: {", ".join(column.choices[:12])}]'
            print(line)


def errors(args):
    """Print the errors column of a spreadsheet Mercado sent back."""
    book = openpyxl.load_workbook(args.returned)
    found = 0
    for ws in category_sheets(book):
        title = title_index(ws)
        if title < 3:
            continue
        for number in range(FIRST_DATA_ROW, ws.max_row + 1):
            message = ws.cell(number, 1).value
            if message:
                found += 1
                name = ws.cell(number, title).value
                print(f'{ws.title} row {number} ({name}): {message}')
    print(f'{found} row(s) with errors')


def fill(args):
    with open(args.spec, encoding='utf-8') as handle:
        spec = json.load(handle)
    book = openpyxl.load_workbook(args.template)
    ws = pick_sheet(book, spec.get('sheet'))
    columns = read_columns(book, ws)
    rows = spec.get('rows')
    if not isinstance(rows, list):
        sys.exit('the spec has no "rows" list; use [] to empty the tab')
    empty_products(ws, columns, len(rows))
    problems = []
    for offset, row in enumerate(rows):
        number = FIRST_DATA_ROW + offset
        problems += check_row(number, row, columns)
        for name, value in row.items():
            if name in columns and not columns[name].system:
                if blank(value):
                    continue
                cell = ws.cell(number, columns[name].index)
                cell.value = value
                if isinstance(value, str):
                    cell.data_type = 's'
    if problems and not args.force:
        sys.exit('NOT SAVED\n' + '\n'.join(problems))
    book.save(args.out)
    print(f'saved {len(rows)} row(s) to {args.out}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    look = commands.add_parser('inspect')
    look.add_argument('template')
    look.set_defaults(run=inspect)
    read = commands.add_parser('errors')
    read.add_argument('returned')
    read.set_defaults(run=errors)
    write = commands.add_parser('fill')
    write.add_argument('template')
    write.add_argument('--spec', required=True)
    write.add_argument('--out', required=True)
    write.add_argument(
        '--force', action='store_true', help='save despite problems'
    )
    write.set_defaults(run=fill)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
