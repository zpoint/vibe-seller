"""One-time upgrade: fold the legacy per-campaign ad files into the
store's three tables.

The old layout wrote ``<campaign_id>.tsv`` and
``<campaign_id>.searchterms.tsv`` under
``store-data/<slug>/ads/<platform>/<country>/`` (and, older still,
under ``stores/<slug>/ads/``), plus whatever dated copies, ``archive/``
snapshots and ``ads-audit/<date>/blocks/`` the runs improvised — on a
long-lived install that came to over a thousand files. The new layout
holds EXACTLY three tables per store, bounded by the number of
entities; this migration is how an upgraded install gets them.

Plain Python, no AI: files whose header does not match the contract
are dropped, not repaired — the user chose to allow the migration to
lose data ("迁移失败了也没关系，下一个任务还会写"). What it does:

1. **Collect.** Every ``*.tsv`` under the two legacy ads trees, at any
   depth. Platform and country come from an ``amazon``/``noon`` path
   component followed by a two-letter one; the campaign id is the
   file stem. The newest mtime per campaign wins; everything else the
   agent improvised is ignored.
2. **Merge.** Store tables that already exist (a new-format task
   synced first) keep their campaigns; the migration only adds the
   ones that are absent. ``CHANGE_LOG`` is the deduped union of every
   ``applied_*`` row found in ANY candidate file.
3. **Write atomically, then verify.** Every table is read back with
   the gate readers: the header must check and the row counts must
   equal what was built.
4. **Only if verification passes**, delete the legacy files —
   everything under ``store-data/<slug>/ads/`` except the three
   tables, then ``store-data/<slug>/ads-audit/`` and
   ``stores/<slug>/ads/``. Never ``reviews/``, ``reports/``,
   ``exports/``, ``fbn/`` or anything outside those three ads paths.
   The normal workspace auto-commit picks the deletions up; no
   history rewrite.

A root marker (``.ads-tables-version``) makes every later boot O(1).
It is written only once EVERY store has passed; a store that fails is
logged and retried on the next boot, having deleted nothing. The whole
run is a boot-time background task (``main.py``: ``create_task`` +
``to_thread``) — it never blocks startup and never sits on the
knowledge-page read path.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from pathlib import Path
import shutil

from app.ads_store_tables import atomic_write, store_lock, write_tsv
from app.ai.stop_gates.ad_tables import (
    CHANGE_LOG_COLUMNS,
    STORE_ADS_FILES,
    STORE_TARGET_COLUMNS,
    STORE_TARGETS_FILE,
    STORE_TERM_COLUMNS,
    STORE_TERMS_FILE,
    change_key,
    read_table,
)
from app.config import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

MARKER_NAME = '.ads-tables-version'
MARKER_VERSION = '1'

# The legacy per-campaign headers, minus the retired ``applied_*``
# columns: a file must NAME these to be a candidate. Anything else
# (odd shapes, raw console exports, reports) is dropped, not repaired.
_TARGET_HEADER = (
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
)
_TERM_HEADER = (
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
_PLATFORMS = ('amazon', 'noon')


def run_if_needed(root: Path | None = None) -> None:
    """The one-time migration; a no-op once the marker is in place."""
    root = root or VIBE_SELLER_DIR
    marker = root / MARKER_NAME
    try:
        if (
            marker.exists()
            and marker.read_text(encoding='utf-8').strip() == MARKER_VERSION
        ):
            return
    except OSError:
        pass  # unreadable marker: run, and let the write retry
    ok = True
    for slug in _store_slugs(root):
        try:
            with store_lock(slug):
                _migrate_store(root, slug)
        except Exception as e:
            ok = False
            logger.warning(
                'ads tables migration for store %s failed '
                '(nothing deleted, will retry next boot): %s',
                slug,
                e,
                exc_info=True,
            )
    if ok:
        try:
            marker.write_text(MARKER_VERSION, encoding='utf-8')
        except OSError as e:
            logger.warning('ads tables marker write failed: %s', e)


def _store_slugs(root: Path) -> list[str]:
    """Every store that has (or had) an ads tree, sorted for logs."""
    slugs: set[str] = set()
    store_data = root / 'store-data'
    if store_data.is_dir():
        slugs |= {d.name for d in store_data.iterdir() if d.is_dir()}
    stores = root / 'stores'
    if stores.is_dir():
        slugs |= {
            d.name
            for d in stores.iterdir()
            if d.is_dir() and (d / 'ads').exists()
        }
    return sorted(slugs)


def _locate(parts: tuple[str, ...]) -> tuple[str, str] | None:
    """``(platform, country)`` from an amazon/noon + 2-letter pair."""
    for i, part in enumerate(parts):
        if part.lower() in _PLATFORMS and i + 1 < len(parts):
            country = parts[i + 1]
            if len(country) == 2 and country.isalpha():
                return (part.lower(), country.upper())
    return None


def _iter_candidates(base: Path):
    """``(path, kind, platform, country, cid)`` for every readable
    legacy TSV under *base*; files whose header does not match the
    contract are skipped (dropped, never repaired)."""
    if not base.is_dir():
        return
    for f in sorted(base.rglob('*')):
        if not f.is_file() or not f.name.endswith('.tsv'):
            continue
        at = _locate(f.parts)
        if at is None:
            continue
        platform, country = at
        if f.name.endswith('.searchterms.tsv'):
            cid = f.name[: -len('.searchterms.tsv')]
            table = read_table(f, _TERM_HEADER)
            if table is None or table.error:
                continue
            yield f, 'terms', platform, country, cid, table
        else:
            cid = f.stem
            table = read_table(f, _TARGET_HEADER)
            if table is None or table.error:
                continue
            yield f, 'targets', platform, country, cid, table


def _mtime_iso(path: Path) -> str:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return datetime.fromtimestamp(mtime, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def _tree_size(path: Path) -> tuple[int, int]:
    """``(files, bytes)`` of *path* (a file or a whole tree)."""
    if path.is_file():
        try:
            return 1, path.stat().st_size
        except OSError:
            return 1, 0
    files = bytes_ = 0
    for f in path.rglob('*'):
        if f.is_file():
            files += 1
            try:
                bytes_ += f.stat().st_size
            except OSError:
                pass
    return files, bytes_


def _remove(path: Path) -> None:
    if not path.exists():
        return  # nothing to sweep on this install
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as e:
        logger.warning('ads tables migration could not remove %s: %s', path, e)


def _verify(
    ads_dir: Path,
    expected: dict[str, int],
) -> None:
    """Read every written table back with the gate readers.

    Raises when a header does not check or a row count moved: the
    caller then deletes nothing and retries on the next boot.
    """
    for name, columns, count in (
        (STORE_TARGETS_FILE, STORE_TARGET_COLUMNS, expected['targets']),
        (STORE_TERMS_FILE, STORE_TERM_COLUMNS, expected['terms']),
        ('CHANGE_LOG.tsv', CHANGE_LOG_COLUMNS, expected['changes']),
    ):
        table = read_table(ads_dir / name, columns)
        if table is None or table.error:
            raise ValueError(
                f'{name}: read-back failed ({table and table.error})'
            )
        if len(table.rows) != count:
            raise ValueError(
                f'{name}: {len(table.rows)} rows read back, {count} built'
            )


def _has_files(base: Path) -> bool:
    """Whether *base* holds at least one file, at any depth."""
    if not base.is_dir():
        return False
    return any(f.is_file() for f in base.rglob('*'))


def _migrate_store(root: Path, slug: str) -> None:
    ads_dir = root / 'store-data' / slug / 'ads'
    legacy_dirs = [
        ads_dir,
        root / 'stores' / slug / 'ads',
    ]
    # A store with no ads tree at all gets no tables: the migration
    # only shapes what the old layout left behind. The test is FILES,
    # not dirs — store creation and old runs leave empty ``ads/``
    # skeletons behind (the real long-lived copy has one), and an
    # empty skeleton is not data. An ``ads-audit/`` alone is
    # improvisation the new design deletes anyway.
    audit_dir = root / 'store-data' / slug / 'ads-audit'
    if not any(_has_files(base) for base in legacy_dirs):
        if audit_dir.exists():
            f, b = _tree_size(audit_dir)
            _remove(audit_dir)
            logger.info(
                'ads tables migration %s: no ads tree, %d ads-audit '
                'file(s) and %d bytes removed, no tables created',
                slug,
                f,
                b,
            )
        return
    before_files, before_bytes = 0, 0
    for base in legacy_dirs:
        f, b = _tree_size(base)
        before_files += f
        before_bytes += b

    # ── collect: newest file per campaign wins, per kind ───────────
    winners: dict[tuple[str, str, str, str], tuple[Path, object]] = {}
    change_rows: dict[tuple[str, ...], dict] = {}
    for base in legacy_dirs:
        for path, kind, platform, country, cid, table in _iter_candidates(base):
            key = (kind, platform, country, cid)
            prev = winners.get(key)
            if prev is None or path.stat().st_mtime > prev[0].stat().st_mtime:
                winners[key] = (path, table)
            # Change rows come from ALL candidate files, deduped.
            for row in table.rows:
                if not row.get('applied_at'):
                    continue
                entry = {
                    'campaign_id': cid,
                    'ad_group': row.get('ad_group', ''),
                    'target': (
                        row.get('search_term', '')
                        if kind == 'terms'
                        else row.get('target', '')
                    ),
                    'match_type': row.get('match_type', ''),
                    'action': row.get('applied_action', ''),
                    'from_bid': row.get('previous_bid', ''),
                    'to_bid': row.get('bid', ''),
                    'applied_at': row.get('applied_at', ''),
                    'task_id': '',
                }
                change_rows.setdefault(change_key('', entry), entry)

    # ── merge: existing new-format tables win their campaigns ──────
    existing_targets = read_table(
        ads_dir / STORE_TARGETS_FILE, STORE_TARGET_COLUMNS
    )
    existing_terms = read_table(ads_dir / STORE_TERMS_FILE, STORE_TERM_COLUMNS)
    existing_changes = read_table(
        ads_dir / 'CHANGE_LOG.tsv', CHANGE_LOG_COLUMNS
    )
    if existing_targets is None or existing_targets.error:
        existing_targets = None
    if existing_terms is None or existing_terms.error:
        existing_terms = None
    if existing_changes is None or existing_changes.error:
        existing_changes = None

    def _combos(table) -> set[tuple[str, str, str]]:
        if table is None:
            return set()
        return {
            (
                r.get('platform', '').strip().lower(),
                r.get('country', '').strip().upper(),
                r.get('campaign_id', ''),
            )
            for r in table.rows
        }

    held_targets = _combos(existing_targets)
    held_terms = _combos(existing_terms)

    def _target_rows(table, locate):
        """A winning targeting file's rows as store rows: one row per
        entity (the LAST row in file order wins — the console lists
        each target once, so a duplicate is a capture artefact), the
        same rule the sync applies."""
        by_entity: dict[tuple[str, ...], dict] = {}
        for row in table.rows:
            built = {
                **row,
                **locate,
                'window_start': '',
                'window_end': '',
                'read_at': read_at,
                'task_id': '',
            }
            key = (
                locate['platform'],
                locate['country'],
                locate['campaign_id'],
                row.get('ad_group', '').lower(),
                row.get('target', '').lower(),
                row.get('match_type', '').lower(),
            )
            by_entity[key] = built
        return list(by_entity.values())

    def _term_rows(table, locate):
        """A winning search-term file's rows as store rows — the TASK
        columns only (the bookkeeping sits on the campaign's TARGETS
        rows), identical full rows dropped the way the sync drops
        them."""
        seen = set()
        out = []
        for row in table.rows:
            built = {**row, **locate}
            key = tuple(built.get(c, '') for c in STORE_TERM_COLUMNS)
            if key in seen:
                continue
            seen.add(key)
            out.append(built)
        return out

    target_rows: list[dict] = []
    term_rows: list[dict] = []
    for (kind, platform, country, cid), (path, table) in sorted(
        winners.items()
    ):
        read_at = _mtime_iso(path)
        locate = {
            'platform': platform,
            'country': country,
            'campaign_id': cid,
        }
        if kind == 'targets':
            if (platform, country, cid) in held_targets:
                continue
            target_rows += _target_rows(table, locate)
        else:
            if (platform, country, cid) in held_terms:
                continue
            term_rows += _term_rows(table, locate)

    merged_targets = list(existing_targets.rows if existing_targets else ())
    merged_targets += target_rows
    merged_terms = list(existing_terms.rows if existing_terms else ())
    merged_terms += term_rows
    merged_changes = list(existing_changes.rows if existing_changes else ())
    known = {change_key(r.get('task_id', ''), r) for r in merged_changes}
    for key, entry in sorted(change_rows.items()):
        if key not in known:
            known.add(key)
            merged_changes.append(entry)

    # ── write atomically, then verify ──────────────────────────────
    ads_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(
        ads_dir / STORE_TARGETS_FILE,
        write_tsv(
            ads_dir / STORE_TARGETS_FILE, STORE_TARGET_COLUMNS, merged_targets
        ),
    )
    atomic_write(
        ads_dir / STORE_TERMS_FILE,
        write_tsv(ads_dir / STORE_TERMS_FILE, STORE_TERM_COLUMNS, merged_terms),
    )
    atomic_write(
        ads_dir / 'CHANGE_LOG.tsv',
        write_tsv(
            ads_dir / 'CHANGE_LOG.tsv', CHANGE_LOG_COLUMNS, merged_changes
        ),
    )
    _verify(
        ads_dir,
        {
            'targets': len(merged_targets),
            'terms': len(merged_terms),
            'changes': len(merged_changes),
        },
    )

    # ── verified: delete the legacy files ──────────────────────────
    deleted_files = deleted_bytes = 0
    try:
        for p in sorted(ads_dir.iterdir()):
            if p.name in STORE_ADS_FILES:
                continue
            f, b = _tree_size(p)
            deleted_files += f
            deleted_bytes += b
            _remove(p)
    except OSError:
        pass  # nothing else to sweep
    for legacy in (
        root / 'store-data' / slug / 'ads-audit',
        root / 'stores' / slug / 'ads',
    ):
        f, b = _tree_size(legacy)
        deleted_files += f
        deleted_bytes += b
        _remove(legacy)
    logger.info(
        'ads tables migration %s: %d files before, %d campaigns, '
        '%d target rows, %d term rows, %d change rows, '
        '%d files deleted, %d bytes freed',
        slug,
        before_files,
        len({k for k in winners if k[0] == 'targets'})
        + len({k for k in winners if k[0] == 'terms'}),
        len(merged_targets),
        len(merged_terms),
        len(merged_changes),
        deleted_files,
        deleted_bytes,
    )
