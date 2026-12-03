"""The ad-audit data contract: fixed-header TSVs the server reads.

An ad task's numbers and decisions live in tab-separated files, not in
the report's prose, so every check on them is a field comparison:

- ``CAMPAIGNS.tsv`` (task dir, audit): one row per campaign per
  marketplace — what was enumerated and how far each was drilled.
- ``TARGETS.tsv`` / ``SEARCH_TERMS.tsv`` (task dir, any ad task): this
  run's targeting and search-term rows, one file per run covering
  every campaign it drilled. The agent writes them with its normal
  tools and calls ``vibe_seller_sync_ad_tables``.
- ``store-data/<slug>/ads/TARGETS.tsv`` / ``SEARCH_TERMS.tsv`` /
  ``CHANGE_LOG.tsv`` (store, written ONLY by ``app.ads_store_tables``):
  the current per-store tables plus the append-only change history —
  the store's record, bounded by its number of entities.
- ``CHANGES.tsv`` (task dir, audit): the proposed changes. The ONLY
  place a recommendation lives; the user approves this file.
- ``EXECUTION_LOG.tsv`` (task dir, execute): the changes actually made.

Headers are checked by NAME (order and extra columns are tolerated), so
older files that still carry a retired column read fine.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from app.config import VIBE_SELLER_DIR

CAMPAIGNS_FILE = 'CAMPAIGNS.tsv'
CHANGES_FILE = 'CHANGES.tsv'
EXECUTION_LOG_FILE = 'EXECUTION_LOG.tsv'

# Task-dir tables: one file per run, written by the agent with its
# normal tools, covering every campaign the run drilled. The store
# tables (below) are the same rows plus bookkeeping columns, written
# only by ``app.ads_store_tables``.
TASK_TARGETS_FILE = 'TARGETS.tsv'
TASK_TERMS_FILE = 'SEARCH_TERMS.tsv'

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
DRILL_STATUSES = ('drilled', 'inactive', 'blocked')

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
ACTIONS = ('raise', 'lower', 'pause', 'negate', 'hold')
BID_ACTIONS = ('raise', 'lower')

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

# ── The per-run tables and the store tables ─────────────────────────
#
# One current table per store plus its change history, bounded by the
# number of entities. The task dir holds this run's files; the store
# holds the merged current state. Execution no longer writes back into
# data files — ``applied_action`` / ``applied_at`` / ``previous_bid``
# on data rows are retired; the record of a change is the task's
# ``EXECUTION_LOG.tsv`` appended into the store ``CHANGE_LOG.tsv``.

TASK_TARGET_COLUMNS = (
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
TASK_TERM_COLUMNS = (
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
STORE_TARGET_COLUMNS = TASK_TARGET_COLUMNS + (
    'window_start',
    'window_end',
    'read_at',
    'task_id',
)
# The store search-term table carries the TASK columns only: the
# bookkeeping (window, read time, task) is per CAMPAIGN and sits on
# the same campaign's TARGETS rows — repeating it on every one of the
# ~150k term rows of a big store costs megabytes for nothing.
STORE_TERM_COLUMNS = TASK_TERM_COLUMNS
CHANGE_LOG_COLUMNS = EXECUTION_COLUMNS + ('task_id',)

STORE_TARGETS_FILE = 'TARGETS.tsv'
STORE_TERMS_FILE = 'SEARCH_TERMS.tsv'
CHANGE_LOG_FILE = 'CHANGE_LOG.tsv'
# ``store-data/<slug>/ads/`` holds EXACTLY these three files.
STORE_ADS_FILES = (STORE_TARGETS_FILE, STORE_TERMS_FILE, CHANGE_LOG_FILE)


@dataclass(frozen=True)
class Table:
    """Rows of one TSV, or the reason it could not be read."""

    rows: tuple[dict, ...] = ()
    error: str | None = None


def read_table(path: Path, columns: tuple[str, ...]) -> Table | None:
    """Read a TSV whose header must name every column in ``columns``.

    ``None`` when the file does not exist. A pipe- or comma-delimited
    file is reported, not parsed as one wide column.
    """
    try:
        text = path.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        return Table(error=f'{path.name}: not UTF-8 text')
    except OSError as e:
        return Table(error=f'{path.name}: unreadable ({e})')
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return Table(error=f'{path.name}: empty')
    if '\t' not in lines[0]:
        return Table(error=f'{path.name}: not tab-separated')
    reader = csv.DictReader(lines, delimiter='\t')
    header = [h.strip().lower() for h in reader.fieldnames or []]
    missing = [c for c in columns if c not in header]
    if missing:
        return Table(error=f'{path.name}: missing columns {", ".join(missing)}')
    rows = []
    for raw in reader:
        row = {
            (k or '').strip().lower(): (v or '').strip()
            for k, v in raw.items()
            if k is not None
        }
        if any(row.values()):
            rows.append(row)
    return Table(rows=tuple(rows))


def number(value: str | None) -> float | None:
    """A cell as a float; ``None`` for blank, ``-``, or not a number.

    Tolerates a trailing ``%`` and thousands separators.
    """
    if value is None:
        return None
    v = value.replace(',', '').replace('%', '').strip()
    if v in ('', '-', '—'):
        return None
    try:
        return float(v)
    except ValueError:
        return None


# ── Store tables ────────────────────────────────────────────────────


def store_ads_dir(slug: str) -> Path:
    """The one ads dir a store has: ``store-data/<slug>/ads``."""
    return VIBE_SELLER_DIR / 'store-data' / slug / 'ads'


def read_store_table(slug: str, name: str, columns: tuple[str, ...]) -> Table:
    """One store table read once, or the reason it could not be.

    Missing and corrupt alike come back as an empty ``Table`` — the
    store table is rebuilt from what the next sync brings, never
    fatal to read. A corrupt file is NAMED in ``error`` so callers
    can report it (and the sync can log the WARNING).
    """
    path = store_ads_dir(slug) / name
    table = read_table(path, columns)
    if table is None:
        return Table()
    return table


def read_store_targets(slug: str) -> Table:
    """The store's current targeting table."""
    return read_store_table(slug, STORE_TARGETS_FILE, STORE_TARGET_COLUMNS)


def read_store_terms(slug: str) -> Table:
    """The store's current search-term table."""
    return read_store_table(slug, STORE_TERMS_FILE, STORE_TERM_COLUMNS)


def read_change_log(slug: str) -> Table:
    """The store's append-only record of applied changes."""
    return read_store_table(slug, CHANGE_LOG_FILE, CHANGE_LOG_COLUMNS)


def change_key(task_id: str, row: dict) -> tuple[str, ...]:
    """The dedupe key a CHANGE_LOG row is known by.

    Shared by the sync (which appends) and the ``ad_changes`` gate
    (which nudges the agent to sync), so the two can never disagree
    about whether a logged change is recorded.
    """
    return (
        task_id,
        row.get('campaign_id', ''),
        row.get('ad_group', '').lower(),
        row.get('target', '').lower(),
        row.get('match_type', '').lower(),
        row.get('action', '').lower(),
        row.get('applied_at', ''),
    )
