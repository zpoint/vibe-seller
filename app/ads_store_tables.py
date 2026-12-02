"""The server-owned store ad tables, written when the agent asks.

``store-data/<slug>/ads/`` holds exactly three files — the current
``TARGETS.tsv``, the current ``SEARCH_TERMS.tsv`` and the append-only
``CHANGE_LOG.tsv`` — and nothing else (the workspace write path
refuses the dir; see ``app.workspace.paths``). They are bounded by the
number of entities the store has, not by the number of runs: per
``(platform, country, campaign_id)`` the rows of the last run that
synced that campaign replace whatever was there.

The agent writes this run's tables in its TASK dir with its normal
tools, then calls the ``vibe_seller_sync_ad_tables`` MCP tool, which
POSTs to ``/api/tasks/{task_id}/ad-tables/sync`` and lands here. There
is no server-side call on task end and no scheduler: the sync runs
when the agent asks for it, after drilling and after each change it
records in ``EXECUTION_LOG.tsv`` (the cooldown check must see a change
at once).

``sync_task`` is BLOCKING (it reads and writes TSVs and takes a
per-store ``threading.Lock``); every caller runs it through
``asyncio.to_thread``. It never raises: a problem is collected into
the :class:`SyncResult` the tool shows the agent. A store table that
is missing or corrupt on disk is treated as empty and rebuilt from
what the run brings — 写失败了也没关系，下一个任务还会写.

Writes are atomic (temp file in the same dir, then ``os.replace``), so
a crash mid-write leaves the previous table intact.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import UTC, datetime
import io
import logging
import os
from pathlib import Path
import tempfile
import threading

from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CAMPAIGNS_FILE,
    CHANGE_LOG_COLUMNS,
    CHANGE_LOG_FILE,
    EXECUTION_COLUMNS,
    EXECUTION_LOG_FILE,
    STORE_TARGET_COLUMNS,
    STORE_TARGETS_FILE,
    STORE_TERM_COLUMNS,
    STORE_TERMS_FILE,
    TASK_TARGET_COLUMNS,
    TASK_TARGETS_FILE,
    TASK_TERM_COLUMNS,
    TASK_TERMS_FILE,
    change_key,
    number,
    read_store_table,
    read_table,
    store_ads_dir,
)
from app.ai.stop_gates.ad_task import store_slug_for, task_dir

logger = logging.getLogger(__name__)

# Metric columns whose cells should be numbers; a non-empty cell that
# is not one (``SAR 12.5``) is stored as written and reported, because
# the checks read through ``number()`` and would see blank anyway.
_METRIC_COLUMNS = (
    'clicks',
    'spend',
    'orders',
    'sales',
    'acos',
    'roas',
    'bid',
)

# ── per-store lock ──────────────────────────────────────────────────
#
# One lock per store slug, shared with the one-time migration
# (``app.workspace.ads_tables_migrate``), so a sync and a migration for
# the same store never interleave. The registry itself is small and
# bounded by the store count.

_locks_guard = threading.Lock()
_store_locks: dict[str, threading.Lock] = {}


def store_lock(slug: str) -> threading.Lock:
    """The lock serialising every writer of one store's ad tables."""
    with _locks_guard:
        lock = _store_locks.get(slug)
        if lock is None:
            lock = _store_locks[slug] = threading.Lock()
        return lock


@dataclass
class SyncResult:
    """What one sync did, as short text the agent reads."""

    campaigns_replaced: int = 0
    rows_written: int = 0
    rows_skipped: int = 0
    change_rows_appended: int = 0
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            'campaigns_replaced': self.campaigns_replaced,
            'rows_written': self.rows_written,
            'rows_skipped': self.rows_skipped,
            'change_rows_appended': self.change_rows_appended,
            'problems': list(self.problems),
        }


# ── reading this run's task-dir tables ──────────────────────────────


def _read_task_tsv(
    path: Path, columns: tuple[str, ...]
) -> tuple[list[dict] | None, list[str]]:
    """One task-dir table, or why it cannot be used.

    ``None`` rows mean "leave the matching store table untouched":
    a file that cannot be read at all. A file this run never wrote
    (missing) is the same thing, silently — an execute task owes no
    drill tables. Rows are normalised exactly like ``read_table``
    (lower-cased header names, stripped cells), duplicates collapsed,
    short or overlong raw lines counted and reported.
    """
    if not path.exists():
        return None, []
    try:
        text = path.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError:
        return None, [f'{path.name}: not UTF-8 text']
    except OSError as e:
        return None, [f'{path.name}: unreadable ({e})']
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return None, [f'{path.name}: empty']
    if '\t' not in lines[0]:
        return None, [f'{path.name}: not tab-separated']
    reader = csv.DictReader(lines, delimiter='\t')
    header = [h.strip().lower() for h in reader.fieldnames or []]
    missing = [c for c in columns if c not in header]
    if missing:
        return None, [f'{path.name}: missing columns {", ".join(missing)}']
    problems: list[str] = []
    rows: list[dict] = []
    seen: set[tuple[str, ...]] = set()
    short = dups = 0
    odd: list[str] = []
    for raw in reader:
        values = [v for k, v in raw.items() if k is not None]
        if len(values) != len(header) or any(v is None for v in values):
            short += 1
        row = {
            (k or '').strip().lower(): (v or '').strip()
            for k, v in raw.items()
            if k is not None
        }
        if not any(row.values()):
            continue
        key = tuple(row.get(c, '') for c in columns)
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        for col in _METRIC_COLUMNS:
            v = row.get(col, '')
            if v and v not in ('-', '—') and number(v) is None:
                odd.append(f'{col}={v!r}')
        rows.append(row)
    if short:
        problems.append(
            f'{path.name}: {short} row(s) with too few or too many cells '
            '— stored as far as they go'
        )
    if dups:
        problems.append(f'{path.name}: {dups} duplicate row(s) dropped')
    if odd:
        problems.append(
            f'{path.name}: {len(odd)} value(s) not a number '
            f'(e.g. {odd[0]}) — stored as written'
        )
    return rows, problems


def _combo(row: dict) -> tuple[str, str, str] | None:
    """The locating key a row's campaign is replaced by, if complete.

    Platform is folded to lower and country to upper — the same
    normalisation ``ad_coverage._combo`` uses — so a run that writes
    ``Amazon/sa`` and one that writes ``amazon/SA`` are the SAME
    campaign, not two growing halves of the table.
    """
    platform = (row.get('platform') or '').strip().lower()
    country = (row.get('country') or '').strip().upper()
    cid = (row.get('campaign_id') or '').strip()
    if not (platform and country and cid):
        return None
    return (platform, country, cid)


def _campaign_windows(task_id: str) -> dict[str, tuple[str, str]]:
    """``campaign_id -> (window_start, window_end)`` from CAMPAIGNS.tsv."""
    table = read_table(task_dir(task_id) / CAMPAIGNS_FILE, CAMPAIGN_COLUMNS)
    if table is None or table.error:
        return {}
    out: dict[str, tuple[str, str]] = {}
    for r in table.rows:
        cid = (r.get('campaign_id') or '').strip()
        if cid:
            out[cid] = (r.get('window_start', ''), r.get('window_end', ''))
    return out


# ── writing ─────────────────────────────────────────────────────────

# Characters that would split or merge rows when the table is read
# back (``str.splitlines`` splits on all of these, not just ``\n``).
# A cell is free text — a search term especially — so they are
# flattened to a plain space on the way in, never stored.
_ROW_BREAKERS = str.maketrans({
    c: ' ' for c in '\t\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'
})


def write_tsv(path: Path, columns: tuple[str, ...], rows: list[dict]) -> str:
    """Serialise rows under ``columns`` (extras dropped, gaps blank).

    Written with ``csv.writer`` so writing matches the ``csv.DictReader``
    the readers use: a cell with a quote in it (``12" pillow``) is
    quoted and comes back exactly as it went in.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter='\t', lineterminator='\n')
    writer.writerow(columns)
    for r in rows:
        writer.writerow([
            str(r.get(c, '')).translate(_ROW_BREAKERS) for c in columns
        ])
    return buf.getvalue()


def atomic_write(path: Path, text: str) -> None:
    """Write a temp file beside *path*, then move it into place.

    A crash mid-write leaves the old table intact; the temp name carries
    the table's own name so a stray one is recognisable (and swept by
    the next sync).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _sweep_temp_files(ads_dir: Path) -> None:
    """Drop temp files earlier syncs left behind (a crashed write)."""
    try:
        leftovers = [
            p
            for p in ads_dir.iterdir()
            if p.name.startswith('.') and '.tmp' in p.name
        ]
    except OSError:
        return
    for p in leftovers:
        try:
            p.unlink()
        except OSError:
            pass


# ── the sync ────────────────────────────────────────────────────────


def _change_key(task_id: str, row: dict) -> tuple[str, ...]:
    """The dedupe key a CHANGE_LOG row is known by (shared contract)."""
    return change_key(task_id, row)


def _apply_execution(rows: list[dict], entry: dict) -> int:
    """Set the logged change's bid/state on the store target rows.

    Matched on ``campaign_id``, ``target`` and ``match_type``; a blank
    ``ad_group`` matches only while the target sits in exactly one ad
    group — the same rule ``ad_changes._matched`` enforces. ``bid``
    becomes ``to_bid``; a ``pause`` also sets ``state`` to paused.
    """
    cid = entry.get('campaign_id', '')
    tgt = entry.get('target', '').lower()
    mt = entry.get('match_type', '').lower()
    ag = entry.get('ad_group', '').lower()
    cands = [
        r
        for r in rows
        if r.get('campaign_id', '') == cid
        and r.get('target', '').lower() == tgt
        and r.get('match_type', '').lower() == mt
    ]
    if ag:
        cands = [r for r in cands if r.get('ad_group', '').lower() == ag]
    elif len({r.get('ad_group', '').lower() for r in cands}) > 1:
        return 0
    to_bid = (entry.get('to_bid') or '').strip()
    pause = (entry.get('action') or '').lower() == 'pause'
    for r in cands:
        if to_bid:
            r['bid'] = to_bid
        if pause:
            r['state'] = 'paused'
    return len(cands)


def _entity_key(row: dict) -> tuple[str, ...]:
    """What makes one ad entity: one row per target of a campaign."""
    return (
        row.get('platform', '').strip().lower(),
        row.get('country', '').strip().upper(),
        row.get('campaign_id', '').strip(),
        row.get('ad_group', '').lower(),
        row.get('target', '').lower(),
        row.get('match_type', '').lower(),
    )


def _sync_locked(task_id: str, slug: str) -> SyncResult:
    res = SyncResult()
    d = task_dir(task_id)
    ads_dir = store_ads_dir(slug)
    _sweep_temp_files(ads_dir)
    windows = _campaign_windows(task_id)
    read_at = datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')

    # ── targets and search terms: replace per campaign ─────────────
    # Each part is read once; ``None`` rows mean the run never wrote
    # the file (nothing to replace), a problem means it could not be
    # used (the store table is left alone for THAT table).
    targets_read = _read_task_tsv(d / TASK_TARGETS_FILE, TASK_TARGET_COLUMNS)
    terms_read = _read_task_tsv(d / TASK_TERMS_FILE, TASK_TERM_COLUMNS)
    res.problems.extend(targets_read[1])
    res.problems.extend(terms_read[1])

    replaced_combos: set[tuple[str, str, str]] = set()
    new_targets: list[dict] | None = None
    new_terms: list[dict] | None = None
    for name, (rows, _probs), columns in (
        (
            STORE_TARGETS_FILE,
            targets_read,
            STORE_TARGET_COLUMNS,
        ),
        (STORE_TERMS_FILE, terms_read, STORE_TERM_COLUMNS),
    ):
        if rows is None:
            continue
        store = read_store_table(slug, name, columns)
        if store.error:
            logger.warning(
                'store ad table %s/%s unreadable, rebuilding: %s',
                slug,
                name,
                store.error,
            )
            res.problems.append(
                f'store {name} was unreadable ({store.error}) — '
                'rebuilt from this run'
            )
        combos: set[tuple[str, str, str]] = set()
        out: list[dict] = []
        if name == STORE_TARGETS_FILE:
            # One row per entity (the user's model: the table is
            # bounded by the number of ads). The console lists each
            # target once, so a duplicate is a capture artefact — the
            # LAST row in file order wins. Search terms keep every
            # row: a key legitimately repeats there (per-day export
            # rows) and the reconciliation sums spend over rows.
            by_entity: dict[tuple[str, ...], dict] = {}
            for row in rows:
                combo = _combo(row)
                if combo is None:
                    res.rows_skipped += 1
                    continue
                combos.add(combo)
                built = {
                    **row,
                    # The stored row carries the normalised casing, so
                    # the key and the row can never disagree.
                    'platform': combo[0],
                    'country': combo[1],
                    'window_start': windows.get(combo[2], ('', ''))[0],
                    'window_end': windows.get(combo[2], ('', ''))[1],
                    'read_at': read_at,
                    'task_id': task_id,
                }
                by_entity[_entity_key(built)] = built
            out = list(by_entity.values())
        else:
            # The store term table carries the TASK columns only: the
            # bookkeeping is per campaign and sits on the campaign's
            # TARGETS rows.
            for row in rows:
                combo = _combo(row)
                if combo is None:
                    res.rows_skipped += 1
                    continue
                combos.add(combo)
                out.append({
                    **row,
                    'platform': combo[0],
                    'country': combo[1],
                })
        replaced_combos |= combos
        res.rows_written += len(out)
        merged = [
            r
            for r in store.rows
            if _combo(r) is None or _combo(r) not in combos
        ] + out
        if name == STORE_TARGETS_FILE:
            new_targets = merged
        else:
            new_terms = merged

    # ── execution log: append, then update the store targets ───────
    log_rows, log_problems = _read_task_tsv(
        d / EXECUTION_LOG_FILE, EXECUTION_COLUMNS
    )
    res.problems.extend(log_problems)
    appended: list[dict] = []
    change_rows: list[dict] = []
    if log_rows is not None:
        change_log = read_store_table(slug, CHANGE_LOG_FILE, CHANGE_LOG_COLUMNS)
        if change_log.error:
            logger.warning(
                'store ad table %s/%s unreadable, rebuilding: %s',
                slug,
                CHANGE_LOG_FILE,
                change_log.error,
            )
            res.problems.append(
                f'store {CHANGE_LOG_FILE} was unreadable '
                f'({change_log.error}) — rebuilt from this run'
            )
        existing = {
            _change_key(r.get('task_id', '') or task_id, r)
            for r in change_log.rows
        }
        for row in log_rows:
            key = _change_key(task_id, row)
            if key in existing:
                continue
            existing.add(key)
            appended.append({**row, 'task_id': task_id})
        res.change_rows_appended = len(appended)
        change_rows = list(change_log.rows) + appended
        if appended:
            atomic_write(
                ads_dir / CHANGE_LOG_FILE,
                write_tsv(
                    ads_dir / CHANGE_LOG_FILE,
                    CHANGE_LOG_COLUMNS,
                    change_rows,
                ),
            )
        if new_targets is None:
            new_targets = list(
                read_store_table(
                    slug, STORE_TARGETS_FILE, STORE_TARGET_COLUMNS
                ).rows
            )
        for row in log_rows:
            _apply_execution(new_targets, row)

    # ── write the store tables ─────────────────────────────────────
    if new_targets is not None:
        atomic_write(
            ads_dir / STORE_TARGETS_FILE,
            write_tsv(
                ads_dir / STORE_TARGETS_FILE,
                STORE_TARGET_COLUMNS,
                new_targets,
            ),
        )
    if new_terms is not None:
        atomic_write(
            ads_dir / STORE_TERMS_FILE,
            write_tsv(
                ads_dir / STORE_TERMS_FILE, STORE_TERM_COLUMNS, new_terms
            ),
        )
    if (
        new_targets is not None or new_terms is not None or log_rows is not None
    ) and not (ads_dir / CHANGE_LOG_FILE).exists():
        # The dir holds exactly three files once a run has synced; an
        # audit with no change yet still leaves an (empty) change log.
        atomic_write(
            ads_dir / CHANGE_LOG_FILE,
            write_tsv(ads_dir / CHANGE_LOG_FILE, CHANGE_LOG_COLUMNS, []),
        )
    res.campaigns_replaced = len(replaced_combos)
    return res


def sync_task(task_id: str, slug: str | None = None) -> SyncResult:
    """Merge this task's ad tables into its store's tables.

    Blocking; call through ``asyncio.to_thread``. ``slug`` may be
    passed by a caller that already knows the store (the API route);
    without one it is looked up from the task row. A task without a
    store is a no-op. Never raises — a failure lands in
    ``SyncResult.problems``.
    """
    if slug is None:
        slug = store_slug_for(task_id)
    if not slug:
        return SyncResult()
    with store_lock(slug):
        try:
            return _sync_locked(task_id, slug)
        except Exception as e:
            logger.warning(
                'ad table sync for task %s failed: %s',
                task_id,
                e,
                exc_info=True,
            )
            return SyncResult(problems=[f'sync failed: {e}'])
