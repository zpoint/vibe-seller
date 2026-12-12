"""Bulk-export sheet I/O for ads_bulk.py: find, map, load, write.

Split out of ads_bulk.py (line budget). Each canonical `Col` is mapped to
the export's own column through its `SP_COLUMN_IDS` sheet, so rows are
read and written by column id, not by a fixed position.
"""

import sys

try:
    import openpyxl
except ImportError:
    sys.exit('error: openpyxl is required (uv pip install openpyxl)')

from ads_schema import (  # noqa: E402  (sibling module, script dir)
    COLUMN_IDS,
    COLUMN_IDS_SHEET,
    HEADER_CHECK,
    NUM_COLS,
    SHEET_NAMES,
    Col,
)


def find_sp_sheet(wb):
    """Return the Sponsored Products Campaigns worksheet, locale-safe."""
    for name in SHEET_NAMES:
        if name in wb.sheetnames:
            return wb[name]
    # Fallback: the sheet whose header row is 52 wide.
    for ws in wb.worksheets:
        if ws.max_column == NUM_COLS and ws.max_row > 1:
            return ws
    sys.exit(
        'error: could not locate the Sponsored Products sheet '
        '(known names: {}, none 52-col wide)'.format(', '.join(SHEET_NAMES))
    )


class SheetHeader(list):
    """The export's header row, verbatim, plus where each `Col` sits in it.

    ``colmap[c]`` is the export's column index for canonical column ``c``
    (None when the export lacks it). Data rows from `load` are already in
    canonical order; `write_upload` maps them back onto this header.
    """

    def __init__(self, cells, colmap):
        super().__init__(cells)
        self.colmap = colmap


def column_map(wb, header):
    """Each `Col`'s index in this export, from its column-id sheet.

    Falls back to the fixed positions (identity) when the export has no
    usable id sheet; `validate_header` then warns if they look wrong.
    """
    if COLUMN_IDS_SHEET in wb.sheetnames:
        rows = list(wb[COLUMN_IDS_SHEET].iter_rows(max_row=2, values_only=True))
        ids = [str(v).strip() if v else '' for v in rows[-1]] if rows else []
        if len(ids) == len(header):
            where = {v: i for i, v in enumerate(ids) if v}
            colmap = [where.get(cid) for cid in COLUMN_IDS]
            if colmap[Col.ENTITY] is not None:
                return colmap, True
    return list(range(NUM_COLS)), False


def validate_header(header, colmap, by_ids):
    """Warn (do not fail) if the mapped header looks unexpected."""
    if not by_ids and len(header) != NUM_COLS:
        print(
            f'warning: header has {len(header)} cols, expected '
            f'{NUM_COLS} and no {COLUMN_IDS_SHEET} sheet to map them -- '
            'positional mapping may be wrong',
            file=sys.stderr,
        )
    for c, accepted in HEADER_CHECK.items():
        idx = colmap[c]
        got = (
            str(header[idx]).strip()
            if idx is not None and idx < len(header)
            else ''
        )
        if got not in accepted:
            print(
                f'warning: col {idx} header {got!r} not in known set '
                f'{accepted} (new locale, or columns moved? values read '
                'for this column may be wrong)',
                file=sys.stderr,
            )


def load(path):
    """Load workbook + SP sheet rows (header, data_rows).

    Data rows come back in canonical `Col` order whatever the export's
    own column order; the header is the export's, verbatim.
    """
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = find_sp_sheet(wb)
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        sys.exit(f'error: SP sheet {ws.title!r} is empty')
    colmap, by_ids = column_map(wb, rows[0])
    header = SheetHeader(rows[0], colmap)
    validate_header(header, colmap, by_ids)
    data = [
        [r[i] if i is not None and i < len(r) else None for i in colmap]
        for r in rows[1:]
    ]
    return wb, ws, header, data


# --- shared upload-sheet writer ----------------------------------------
def blank_row():
    return [None] * NUM_COLS


def write_upload(ws_title, header, out_rows, out_path):
    """Write an upload workbook: cloned header + Create/Update data rows.

    Reusing the downloaded header row verbatim is what makes the upload
    locale-robust -- it is the exact header this account's Amazon emits
    and therefore the only one we know its validator accepts.
    """
    colmap = getattr(header, 'colmap', list(range(NUM_COLS)))
    out = openpyxl.Workbook()
    ws = out.active
    ws.title = ws_title
    ws.append(list(header))
    for r in out_rows:
        cells = [None] * len(header)
        for c, value in enumerate(r):
            if value is None:
                continue
            idx = colmap[c]
            if idx is None or idx >= len(cells):
                sys.exit(
                    f'error: this export has no column for {COLUMN_IDS[c]} '
                    f'(value {value!r}); not writing an upload Amazon would '
                    'misread'
                )
            cells[idx] = value
        ws.append(cells)
    out.save(out_path)
    print(f'wrote {len(out_rows)} data row(s) -> {out_path}')
