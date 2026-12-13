#!/usr/bin/env python3
"""Validate the ad-task TSVs before submitting the result.

``validate <file> [<file> ...]`` checks the files the server reads —
``CAMPAIGNS.tsv``, ``TARGETS.tsv``, ``SEARCH_TERMS.tsv``,
``CHANGES.tsv``, ``EXECUTION_LOG.tsv`` — against the shape the data
contract fixes, so write-and-check is one round instead of a tail of
hand-rolled reads. The table is told by the FILE NAME; a file named
otherwise is refused (validate the contract's files, not scratch).

What it checks (and only this — coverage, reconciliation and the store
rules are the server's own checks, with the server's tolerances; this
script never guesses at them):

* readable UTF-8, non-empty, tab-separated, every required column
  present by name (order and extra columns are fine, as in the server);
* every row has as many cells as the header;
* numeric columns carry plain numbers when they carry anything
  (``12.5``, never ``SAR 12.5``);
* ``CHANGES.tsv``: a real ``action`` word, a ``target_bid`` where the
  action needs one, a bid change that moves the way its action says;
* ``CAMPAIGNS.tsv``: a known ``drill_status``, ``YYYY-MM-DD`` windows;
* ``EXECUTION_LOG.tsv``: a real ``action`` word, ``from_bid`` /
  ``to_bid`` on a bid change.

Exit 0 when every file is clean, 1 otherwise — one line per problem,
then a summary line per file. Numbers are parsed the way the server
parses them (a trailing ``%`` or thousands separators read through),
but flagged as not plain anyway: the contract says plain numbers.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import re
import sys

CAMPAIGN_COLUMNS = (
    'platform',
    'country',
    'campaign_id',
    'name',
    'type',
    'state',
    'currency',
    'window_start',
    'window_end',
    'spend',
    'clicks',
    'orders',
    'sales',
    'drill_status',
    'note',
)
TARGET_COLUMNS = (
    'platform',
    'country',
    'campaign_id',
    'ad_group',
    'target',
    'match_type',
    'state',
    'bid',
    'currency',
    'clicks',
    'spend',
    'orders',
    'sales',
    'acos',
    'roas',
)
TERM_COLUMNS = (
    'platform',
    'country',
    'campaign_id',
    'ad_group',
    'search_term',
    'source_target',
    'match_type',
    'currency',
    'clicks',
    'spend',
    'orders',
    'sales',
    'roas',
)
CHANGE_COLUMNS = (
    'platform',
    'country',
    'campaign_id',
    'ad_group',
    'target',
    'match_type',
    'action',
    'current_bid',
    'target_bid',
    'acos',
    'roas',
    'cpc',
    'reason',
)
EXECUTION_COLUMNS = (
    'campaign_id',
    'ad_group',
    'target',
    'match_type',
    'action',
    'from_bid',
    'to_bid',
    'applied_at',
)

TABLES = {
    'CAMPAIGNS.tsv': CAMPAIGN_COLUMNS,
    'TARGETS.tsv': TARGET_COLUMNS,
    'SEARCH_TERMS.tsv': TERM_COLUMNS,
    'CHANGES.tsv': CHANGE_COLUMNS,
    'EXECUTION_LOG.tsv': EXECUTION_COLUMNS,
}

ACTIONS = ('raise', 'lower', 'pause', 'negate', 'hold')
BID_ACTIONS = ('raise', 'lower')
DRILL_STATUSES = ('drilled', 'inactive', 'blocked')

# Columns whose non-empty cells must be plain numbers. ``clicks`` and
# ``orders`` are counts; the rest are money or ratios.
_NUMERIC = {
    'clicks',
    'orders',
    'spend',
    'sales',
    'acos',
    'roas',
    'bid',
    'cpc',
    'current_bid',
    'target_bid',
    'from_bid',
    'to_bid',
}

_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_PLAIN = re.compile(r'^-?\d+(\.\d+)?$')


def _number(value: str):
    """A cell as a float, the way the server reads it; None if not one."""
    v = (value or '').replace(',', '').replace('%', '').strip()
    if v in ('', '-', '—'):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def validate(path: Path) -> list[str]:
    """The problems with one TSV (empty when it holds to the contract)."""
    name = path.name
    if name not in TABLES:
        return [
            f'{name}: not one of {", ".join(TABLES)} — the validator '
            "checks the contract's own files"
        ]
    columns = TABLES[name]
    try:
        text = path.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        return [f'{name}: does not exist']
    except UnicodeDecodeError:
        return [f'{name}: not UTF-8 text']
    except OSError as e:
        return [f'{name}: unreadable ({e})']
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return [f'{name}: empty']
    if '\t' not in lines[0]:
        return [
            f'{name}: not tab-separated (a pipe- or comma-delimited file '
            'reads as one column and every figure in it is lost)'
        ]
    problems: list[str] = []
    reader = csv.DictReader(lines, delimiter='\t')
    header = [h.strip().lower() for h in reader.fieldnames or []]
    missing = [c for c in columns if c not in header]
    if missing:
        problems.append(f'{name}: missing columns {", ".join(missing)}')
        return problems
    for i, raw in enumerate(reader, start=2):
        cells = [v for k, v in raw.items() if k is not None]
        row = {
            (k or '').strip().lower(): (v or '').strip()
            for k, v in raw.items()
            if k is not None
        }
        if not any(row.values()):
            continue
        where = f'{name}:{i}'
        if any(v is None for v in raw.values()) or len(cells) != len(header):
            problems.append(
                f'{where}: {len(cells)} cell(s) for {len(header)} '
                'columns — a row must carry every column'
            )
        for col, value in row.items():
            if col in _NUMERIC and value and _number(value) is None:
                problems.append(
                    f'{where}: {col}={value!r} is not a number — plain '
                    'numbers only, the currency has its own column'
                )
            elif (
                col in _NUMERIC
                and value
                and _number(value) is not None
                and not _PLAIN.match(value)
            ):
                problems.append(
                    f'{where}: {col}={value!r} is not plain — write '
                    f'{_number(value):g}'
                )
        if name == 'CAMPAIGNS.tsv':
            status = row.get('drill_status', '')
            if status and status not in DRILL_STATUSES:
                problems.append(
                    f'{where}: drill_status {status!r} — one of '
                    f'{"/".join(DRILL_STATUSES)}'
                )
            for col in ('window_start', 'window_end'):
                value = row.get(col, '')
                if value and not _DATE.match(value):
                    problems.append(f'{where}: {col}={value!r} — YYYY-MM-DD')
        if name == 'CHANGES.tsv':
            action = row.get('action', '').lower()
            if action not in ACTIONS:
                problems.append(
                    f'{where}: action {row.get("action")!r} — one of '
                    f'{" / ".join(ACTIONS)}'
                )
                continue
            target = _number(row.get('target_bid', ''))
            if action in BID_ACTIONS and target is None:
                problems.append(f'{where}: {action} without a target_bid')
            current = _number(row.get('current_bid', ''))
            if (
                action in BID_ACTIONS
                and current is not None
                and target is not None
                and (
                    (action == 'raise' and target <= current)
                    or (action == 'lower' and target >= current)
                )
            ):
                problems.append(
                    f'{where}: {action} from {current:g} to {target:g} '
                    'goes the other way'
                )
        if name == 'EXECUTION_LOG.tsv':
            action = row.get('action', '').lower()
            if action not in ACTIONS:
                problems.append(
                    f'{where}: action {row.get("action")!r} — one of '
                    f'{" / ".join(ACTIONS)}'
                )
            elif (
                action in BID_ACTIONS
                and not row.get('from_bid')
                and not row.get('to_bid')
            ):
                problems.append(f'{where}: {action} without from_bid / to_bid')
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Check the ad-task TSVs against the data contract.'
    )
    sub = parser.add_subparsers(dest='command', required=True)
    check = sub.add_parser(
        'validate', help='validate TSV(s), named as the contract'
    )
    check.add_argument(
        'files', nargs='+', help='TSV(s) to validate, named as the contract'
    )
    args = parser.parse_args(argv)

    failed = False
    for arg in args.files:
        problems = validate(Path(arg))
        if problems:
            failed = True
            for p in problems:
                print(p)
            print(f'{arg}: {len(problems)} problem(s)')
        else:
            print(f'{arg}: ok')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
