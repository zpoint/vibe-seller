#!/usr/bin/env python3
"""Validate the ad-task TSVs, and do the audit's arithmetic.

``validate <file> [<file> ...]`` checks the files the server reads —
``CAMPAIGNS.tsv``, ``TARGETS.tsv``, ``SEARCH_TERMS.tsv``,
``CHANGES.tsv``, ``EXECUTION_LOG.tsv`` — against the shape the data
contract fixes, so write-and-check is one round instead of a tail of
hand-rolled reads. The table is told by the FILE NAME; a file named
otherwise is refused (validate the contract's files, not scratch).

``summary`` reads the drilled TSVs from the task dir plus the store's
notes and prints the numbers an audit decides on: window, store
totals, AOV, per-row ACOS/ROAS/CPC with the row's minimum bid, the
reconciliation ratios, and the resolved thresholds. Every threshold
and the margin carries its provenance — ``default``, a notes line
(``stores/<slug>/notes.md:12``), or ``this task`` with the user's own
words — so a questioned number can be answered from where it came.
Every run also writes that same output to ``SUMMARY.txt`` beside the
TSVs (overwriting the previous one), so the report's numbers have an
artifact to answer from whichever command ran it.
The arithmetic is the script's; the
judgment and the numbers reported to the user stay the agent's.

Thresholds parse notes EXACTLY as the server's checks do
(``app/ai/stop_gates/ad_rules.py``); a unit test pins the two equal,
so the script and the server can never disagree about what a store's
standard is.

Exit 0 on success, 1 on any problem — one line per problem, each
naming the file, the row, and what is wrong. A missing number is
never invented: an undefined ratio prints ``-``.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import re
import sys

SUMMARY_NAME = 'SUMMARY.txt'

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


def _read_rows(path: Path, columns: tuple[str, ...]):
    """One table's rows as ``(line_number, row_dict)``, plus problems.

    The reading half of both commands: file-level errors, the header
    check by name, and per-row cell-count problems, each naming
    ``<file>:<line>``. Rows keep their line number so `summary` can
    cite provenance the same way.
    """
    name = path.name
    try:
        text = path.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        return None, [f'{name}: does not exist']
    except UnicodeDecodeError:
        return None, [f'{name}: not UTF-8 text']
    except OSError as e:
        return None, [f'{name}: unreadable ({e})']
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return None, [f'{name}: empty']
    if '\t' not in lines[0]:
        return None, [
            f'{name}: not tab-separated (a pipe- or comma-delimited file '
            'reads as one column and every figure in it is lost)'
        ]
    problems: list[str] = []
    reader = csv.DictReader(lines, delimiter='\t')
    header = [h.strip().lower() for h in reader.fieldnames or []]
    missing = [c for c in columns if c not in header]
    if missing:
        return None, [f'{name}: missing columns {", ".join(missing)}']
    rows: list[tuple[int, dict]] = []
    for i, raw in enumerate(reader, start=2):
        cells = [v for k, v in raw.items() if k is not None]
        row = {
            (k or '').strip().lower(): (v or '').strip()
            for k, v in raw.items()
            if k is not None
        }
        if not any(row.values()):
            continue
        if any(v is None for v in raw.values()) or len(cells) != len(header):
            problems.append(
                f'{name}:{i}: {len(cells)} cell(s) for {len(header)} '
                'columns — a row must carry every column'
            )
        rows.append((i, row))
    return rows, problems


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


# ── summary: the audit's arithmetic, with provenance ────────────────
#
# The threshold defaults and the notes-parsing regexes mirror the
# server's ``app/ai/stop_gates/ad_rules.py`` EXACTLY — a unit test
# pins the two equal, so this script and the server's checks can
# never disagree about what a store's standard is. ``margin`` is the
# script's own row (the server's checks judge recommendations, not
# the margin); its default follows the data contract: assume 25% and
# say so.

THRESHOLDS = {
    'acos_no_lower': 25.0,
    'scale_roas': 5.0,
    'reconcile_tolerance': 0.15,
    'noon_reconcile_floor': 0.85,
    'change_cooldown_days': 7.0,
    'cpc_floor_multiplier': 1.1,
    'margin': 25.0,
}

_OVERRIDE_RES: dict[str, re.Pattern[str]] = {
    key: re.compile(
        r'^[ \t]*(?:[-*][ \t]+)?(?:`|\*\*)?'
        + key.replace('_', '[_ ]?')
        + r'[ \t]*[:=][ \t]*(\d+(?:\.\d+)?)[ \t]*%?(?:`|\*\*)?'
        + r'(?:[ \t]+(?:-{1,2}|[—–])[ \t][^\n]*'
        + r'|[ \t]*\([^\n]*)?[ \t]*$',
        re.IGNORECASE,
    )
    for key in THRESHOLDS
}


class Provenance:
    """Where one resolved number came from, in one line of text."""

    def __init__(self, source: str, detail: str = ''):
        self.source = source  # 'default' | 'notes' | 'this task'
        self.detail = detail

    def __str__(self) -> str:
        if self.source == 'notes':
            return f'notes line {self.detail}'
        if self.source == 'this task':
            return f'this task ({self.detail})'
        return 'default'


def resolve_thresholds(
    notes_path: Path | None,
    notes_text: str | None,
    task_sets: list[tuple[str, float, str]],
) -> dict[str, tuple[float, Provenance]]:
    """Effective thresholds: this task's words > the notes line > default.

    *notes_text* is the notes file's contents (read by the caller so a
    missing file is told apart from an empty one); *task_sets* are the
    ``(key, value, why)`` the caller passed with ``--set`` — the
    user's own words for this task, which beat the store's standing
    standard exactly as the data contract orders them.
    """
    out: dict[str, tuple[float, Provenance]] = {}
    for key, default in THRESHOLDS.items():
        out[key] = (default, Provenance('default'))
    if notes_text:
        for i, line in enumerate(notes_text.splitlines(), start=1):
            for key, rx in _OVERRIDE_RES.items():
                if rx.fullmatch(line):
                    found = rx.match(line)
                    out[key] = (
                        float(found.group(1)),
                        Provenance('notes', f'{notes_path}:{i}'),
                    )
    for key, value, why in task_sets:
        if key in out:
            out[key] = (value, Provenance('this task', why or 'user said'))
    return out


def _fmt(value: float | None, spec: str = '.2f') -> str:
    return '-' if value is None else format(value, spec)


def summary(
    notes_path: Path | None,
    task_sets: list[tuple[str, float, str]],
    cwd: Path = Path(),
) -> tuple[list[str], bool]:
    """The audit's numbers, as lines of text, and whether they hold up.

    Problems come back as the lines with ``ok=False`` — one line each
    naming the file, the row, and what is wrong; the caller prints
    them and exits 1. Every number comes from a TSV cell or a named
    threshold; nothing is invented, and an undefined ratio prints
    ``-``.
    """
    campaigns, p1 = _read_rows(cwd / 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS)
    targets, p2 = _read_rows(cwd / 'TARGETS.tsv', TARGET_COLUMNS)
    terms, p3 = _read_rows(cwd / 'SEARCH_TERMS.tsv', TERM_COLUMNS)
    if campaigns is None or targets is None or terms is None:
        missing = [
            n
            for n, r in (
                ('CAMPAIGNS.tsv', campaigns),
                ('TARGETS.tsv', targets),
                ('SEARCH_TERMS.tsv', terms),
            )
            if r is None
        ]
        return (
            [
                'summary reads CAMPAIGNS.tsv, TARGETS.tsv and '
                f'SEARCH_TERMS.tsv from the task dir; missing: '
                f'{", ".join(missing)} — enumerate and drill first '
                '(audit-quickref §3–4)'
            ]
            + (p1 + p2 + p3),
            False,
        )
    problems = p1 + p2 + p3
    for rows, cols, name in (
        (campaigns, CAMPAIGN_COLUMNS, 'CAMPAIGNS.tsv'),
        (targets, TARGET_COLUMNS, 'TARGETS.tsv'),
        (terms, TERM_COLUMNS, 'SEARCH_TERMS.tsv'),
    ):
        for i, row in rows:
            for col in _NUMERIC:
                v = row.get(col, '')
                if v and _number(v) is None:
                    problems.append(
                        f'{name}:{i}: {col}={v!r} is not a number — fix the '
                        'cell or re-read the page it came from'
                    )
    if problems:
        return problems, False

    notes_text = None
    if notes_path is not None:
        try:
            notes_text = notes_path.read_text(encoding='utf-8')
        except OSError as e:
            return [f'{notes_path}: unreadable ({e})'], False
    th = resolve_thresholds(notes_path, notes_text, task_sets)
    margin = th['margin'][0]
    floor_mult = th['cpc_floor_multiplier'][0]

    out: list[str] = []

    # ── window and store totals ────────────────────────────────────
    windows = {
        (r.get('window_start', ''), r.get('window_end', ''))
        for _, r in campaigns
        if r.get('window_start') or r.get('window_end')
    }
    if len(windows) == 1:
        w = next(iter(windows))
        out.append(f'window: {w[0]} .. {w[1]} (CAMPAIGNS.tsv, every row)')
    elif windows:
        out.append(
            f'window: rows disagree {sorted(windows)} — re-pin ONE window '
            '(audit-quickref §2)'
        )
    else:
        out.append('window: no window_start/window_end in CAMPAIGNS.tsv')

    def _sum(rows, column: str) -> float:
        return sum(_number(r.get(column)) or 0.0 for _, r in rows)

    spend = _sum(targets, 'spend')
    sales = _sum(targets, 'sales')
    orders = _sum(targets, 'orders')
    clicks = _sum(targets, 'clicks')
    aov = sales / orders if orders else None
    out.append(
        f'store totals (TARGETS.tsv): spend {spend:.2f}, sales {sales:.2f}, '
        f'orders {orders:g}, clicks {clicks:g}'
    )
    out.append(f'AOV (sales/orders): {_fmt(aov)}')

    # ── thresholds with provenance ─────────────────────────────────
    out.append('thresholds (every value carries where it came from):')
    for key in THRESHOLDS:
        value, prov = th[key]
        out.append(f'  {key} = {value:g}  [{prov}]')
    out.append(
        f'  break-even ACOS = margin = {margin:g}%: a target above it '
        'loses money on every order'
    )

    # ── per-target rows ────────────────────────────────────────────
    out.append(
        'per-target (campaign_id, target, match, state, bid, clicks, '
        'spend, orders, sales, ACOS%, ROAS, CPC, min-bid):'
    )
    for _, r in targets:
        s, c = _number(r.get('spend')), _number(r.get('sales'))
        k = _number(r.get('clicks'))
        acos = (s / c * 100.0) if (s is not None and c) else None
        roas = (c / s) if (c is not None and s) else None
        cpc = (s / k) if (s is not None and k) else None
        min_bid = cpc * floor_mult if cpc is not None else None
        out.append(
            '\t'.join((
                r.get('campaign_id', ''),
                r.get('target', ''),
                r.get('match_type', ''),
                r.get('state', ''),
                r.get('bid', ''),
                r.get('clicks', ''),
                r.get('spend', ''),
                r.get('orders', ''),
                r.get('sales', ''),
                _fmt(acos, '.1f'),
                _fmt(roas),
                _fmt(cpc),
                _fmt(min_bid),
            ))
        )
        if cpc is None and (s or 0) > 0:
            out.append(
                f'  note {r.get("target", "")}: spend but no clicks — no '
                'CPC, so no bid floor; propose no lower for it'
            )

    # ── reconciliation, the server's own math ──────────────────────
    out.append('reconciliation (search terms vs targeting vs CAMPAIGNS):')
    floor = th['noon_reconcile_floor'][0]
    ceiling = 1.0 + th['reconcile_tolerance'][0]
    for _, c in campaigns:
        cid = c.get('campaign_id', '')
        label = f'{c.get("platform", "")} {c.get("country", "")} {cid}'
        t_rows = [r for _, r in targets if r.get('campaign_id', '') == cid]
        s_rows = [r for _, r in terms if r.get('campaign_id', '') == cid]
        if not t_rows:
            out.append(
                f'  {label}: no targeting rows — drilled? '
                f'(drill_status={c.get("drill_status", "")})'
            )
            continue
        t_spend = sum(_number(r.get('spend')) or 0.0 for r in t_rows)
        s_spend = sum(_number(r.get('spend')) or 0.0 for r in s_rows)
        if t_spend > 0:
            ratio = s_spend / t_spend
            verdict = 'ok' if floor <= ratio <= ceiling else 'OUT OF RANGE'
            out.append(
                f'  {label}: targeting {t_spend:.2f}, search terms '
                f'{s_spend:.2f} (x{ratio:.2f}; floor {floor:g}, ceiling '
                f'{ceiling:g}) — {verdict}'
            )
        c_spend = _number(c.get('spend'))
        if c_spend and t_spend:
            tol = max(1.0, c_spend * th['reconcile_tolerance'][0])
            verdict = 'ok' if abs(c_spend - t_spend) <= tol else 'DISAGREES'
            out.append(
                f'  {label}: CAMPAIGNS.tsv spend {c_spend:.2f} vs targeting '
                f'{t_spend:.2f} (tolerance {tol:.2f}) — {verdict}'
            )
    return out, True


def _parse_set(text: str) -> tuple[str, float, str]:
    """``key=value`` (with the value a plain number), for ``--set``."""
    key, sep, rest = text.partition('=')
    if not sep:
        raise argparse.ArgumentTypeError(
            f'{text!r}: expected key=value (e.g. margin=40)'
        )
    key = key.strip().lower()
    if key not in THRESHOLDS:
        raise argparse.ArgumentTypeError(
            f'{key!r}: not a threshold ({", ".join(THRESHOLDS)})'
        )
    value = _number(rest.strip())
    if value is None:
        raise argparse.ArgumentTypeError(
            f'{key}: {rest.strip()!r} is not a number'
        )
    return key, value, ''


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
    total = sub.add_parser(
        'summary',
        help='the audit arithmetic over the task dir TSVs + store notes '
        '(also saved as SUMMARY.txt beside them)',
    )
    total.add_argument(
        '--notes',
        type=Path,
        default=None,
        help="the store's notes.md (default: the one stores/*/notes.md)",
    )
    total.add_argument(
        '--set',
        dest='sets',
        type=_parse_set,
        action='append',
        default=[],
        metavar='KEY=VALUE',
        help='a value the user stated for THIS task, e.g. --set margin=40',
    )
    total.add_argument(
        '--because',
        dest='becauses',
        default=[],
        action='append',
        help="the user's own words for the preceding --set",
    )
    args = parser.parse_args(argv)

    if args.command == 'validate':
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

    notes_path = args.notes
    if notes_path is None:
        found = sorted(Path('stores').glob('*/notes.md'))
        if len(found) == 1:
            notes_path = found[0]
        elif found:
            print(
                'several stores are linked in; pass --notes for the one '
                f'this task works on: {", ".join(str(p) for p in found)}'
            )
            return 1
    task_sets: list[tuple[str, float, str]] = []
    for i, (key, value, _) in enumerate(args.sets):
        why = args.becauses[i] if i < len(args.becauses) else ''
        task_sets.append((key, value, why))
    lines, ok = summary(notes_path, task_sets)
    text = '\n'.join(lines) + '\n'
    (Path() / SUMMARY_NAME).write_text(text, encoding='utf-8')
    for line in lines:
        print(line)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
