"""ads_store_tables: the sync that writes the store's three ad tables.

The corruption matrix is the point: whatever a task file or a store
table looks like on disk, the sync never raises, the store tables stay
readable, and the problem is NAMED (in the result the agent reads, or
a WARNING in the log). 写坏了下次能自愈.
"""

import csv
import io
from pathlib import Path
import threading
import time
import uuid

import pytest

from app import ads_store_tables
from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CHANGE_LOG_FILE,
    EXECUTION_COLUMNS,
    STORE_TARGETS_FILE,
    STORE_TERMS_FILE,
    TASK_TARGET_COLUMNS,
    TASK_TERM_COLUMNS,
    read_change_log,
    read_store_targets,
    read_store_terms,
    store_ads_dir,
)
from app.config import VIBE_SELLER_DIR
from app.workspace.paths import WorkspacePaths
from tests.unit.ad_fixtures import write_tsv

pytestmark = pytest.mark.unit


def _task(task_id: str) -> 'TaskDir':
    return TaskDir(task_id)


class TaskDir:
    """A task's dir with this run's ad tables."""

    def __init__(self, task_id: str):
        self.id = task_id
        self.dir = VIBE_SELLER_DIR / 'tasks' / task_id
        self.dir.mkdir(parents=True, exist_ok=True)

    def targets(self, rows: list[dict]) -> None:
        write_tsv(self.dir / 'TARGETS.tsv', TASK_TARGET_COLUMNS, rows)

    def terms(self, rows: list[dict]) -> None:
        write_tsv(self.dir / 'SEARCH_TERMS.tsv', TASK_TERM_COLUMNS, rows)

    def campaigns(self, rows: list[dict]) -> None:
        write_tsv(self.dir / 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS, rows)

    def execution(self, rows: list[dict]) -> None:
        write_tsv(self.dir / 'EXECUTION_LOG.tsv', EXECUTION_COLUMNS, rows)


def _target_row(**kw) -> dict:
    row = {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': 'A1234567',
        'ad_group': 'g1',
        'target': 'widget',
        'match_type': 'exact',
        'state': 'enabled',
        'bid': '1.00',
        'currency': 'SAR',
        'clicks': '10',
        'spend': '8.00',
        'orders': '2',
        'sales': '40.00',
        'acos': '20',
        'roas': '5',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _term_row(**kw) -> dict:
    row = {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': 'A1234567',
        'ad_group': 'g1',
        'search_term': 'widget buy',
        'source_target': 'widget',
        'match_type': 'exact',
        'currency': 'SAR',
        'clicks': '4',
        'spend': '3.00',
        'orders': '1',
        'sales': '20.00',
        'roas': '6.7',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _campaign_row(cid: str, **kw) -> dict:
    row = {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': cid,
        'name': f'camp {cid}',
        'type': 'sp',
        'state': 'enabled',
        'currency': 'SAR',
        'window_start': '2026-11-25',
        'window_end': '2026-12-01',
        'spend': '8.00',
        'clicks': '10',
        'orders': '2',
        'sales': '40.00',
        'drill_status': 'drilled',
        'note': '',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _logged(**kw) -> dict:
    row = {
        'campaign_id': 'A1234567',
        'ad_group': 'g1',
        'target': 'widget',
        'match_type': 'exact',
        'action': 'lower',
        'from_bid': '1.00',
        'to_bid': '0.90',
        'applied_at': '2026-12-01T00:00:00+00:00',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _sync(task: TaskDir, slug: str):
    return ads_store_tables.sync_task(task.id, slug)


# ── the happy path ──────────────────────────────────────────────────


def test_an_audit_sync_writes_exactly_three_files():
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.campaigns([_campaign_row('A1234567')])
    task.targets([_target_row()])
    task.terms([_term_row()])
    res = _sync(task, slug)
    assert res.problems == [], res.problems
    assert sorted(p.name for p in store_ads_dir(slug).iterdir()) == sorted([
        STORE_TARGETS_FILE,
        STORE_TERMS_FILE,
        CHANGE_LOG_FILE,
    ])
    targets = read_store_targets(slug)
    assert not targets.error and len(targets.rows) == 1
    row = targets.rows[0]
    assert row['window_start'] == '2026-11-25'
    assert row['window_end'] == '2026-12-01'
    assert row['task_id'] == task.id
    assert row['read_at']
    terms = read_store_terms(slug)
    assert not terms.error and terms.rows[0]['search_term'] == 'widget buy'
    assert read_change_log(slug).rows == ()


def test_a_partial_rerun_replaces_only_its_campaigns():
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    first = _task(f'sync-{uuid.uuid4().hex[:8]}')
    first.targets([
        _target_row(),
        _target_row(campaign_id='A7654321', target='gadget'),
    ])
    first.terms([_term_row()])
    _sync(first, slug)
    second = _task(f'sync-{uuid.uuid4().hex[:8]}')
    second.targets([_target_row(bid='2.00')])
    res = _sync(second, slug)
    assert res.problems == []
    rows = read_store_targets(slug).rows
    by_cid = {r['campaign_id']: r for r in rows}
    assert by_cid['A1234567']['bid'] == '2.00'
    assert by_cid['A1234567']['task_id'] == second.id
    # The campaign the rerun did not cover keeps the first run's rows.
    assert by_cid['A7654321']['bid'] == '1.00'
    assert by_cid['A7654321']['task_id'] == first.id


def test_an_execution_appends_the_log_and_updates_the_bid():
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row()])
    _sync(task, slug)
    task.execution([_logged()])
    res = _sync(task, slug)
    assert res.problems == []
    assert res.change_rows_appended == 1
    log = read_change_log(slug).rows
    assert len(log) == 1 and log[0]['task_id'] == task.id
    row = read_store_targets(slug).rows[0]
    assert row['bid'] == '0.90'
    # A repeat sync adds nothing and changes nothing.
    res = _sync(task, slug)
    assert res.change_rows_appended == 0
    assert len(read_change_log(slug).rows) == 1
    assert read_store_targets(slug).rows[0]['bid'] == '0.90'


def test_a_pause_sets_state_and_a_blank_ad_group_needs_one_group():
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([
        _target_row(),
        _target_row(campaign_id='A7654321', target='gadget', ad_group='g1'),
        _target_row(campaign_id='A7654321', target='gadget', ad_group='g2'),
    ])
    _sync(task, slug)
    task.execution([
        _logged(campaign_id='A1234567', ad_group='', action='pause', to_bid=''),
        _logged(campaign_id='A7654321', target='gadget', ad_group=''),
    ])
    res = _sync(task, slug)
    assert res.problems == []
    rows = {r['campaign_id']: r for r in read_store_targets(slug).rows}
    assert rows['A1234567']['state'] == 'paused'
    assert rows['A1234567']['bid'] == '1.00'  # pause carries no to_bid
    # 'gadget' sits in two ad groups: a blank ad_group names none.
    for r in read_store_targets(slug).rows:
        if r['campaign_id'] == 'A7654321':
            assert r['bid'] == '1.00'


def test_a_task_without_a_store_is_a_no_op():
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row()])
    res = ads_store_tables.sync_task(task.id)  # no slug, no DB row
    assert res.campaigns_replaced == 0 and res.problems == []


def test_casing_differences_are_one_campaign():
    """``Amazon/sa`` and ``amazon/SA`` are the same campaign: the
    second run replaces the first, it does not grow the table."""
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    first = _task(f'sync-{uuid.uuid4().hex[:8]}')
    first.targets([_target_row(platform='Amazon', country='sa')])
    first.terms([_term_row(platform='Amazon', country='sa')])
    _sync(first, slug)
    second = _task(f'sync-{uuid.uuid4().hex[:8]}')
    second.targets([_target_row(bid='2.00')])
    second.terms([_term_row()])
    res = _sync(second, slug)
    assert res.problems == []
    assert res.campaigns_replaced == 1
    targets = read_store_targets(slug).rows
    assert len(targets) == 1
    assert (targets[0]['platform'], targets[0]['country']) == (
        'amazon',
        'SA',
    )
    assert len(read_store_terms(slug).rows) == 1


def test_free_text_cells_round_trip():
    """A search term with quotes or a tab inside must not merge or
    split rows when the store table is read back. The task file is
    written the way a correct TSV writer would (csv quoting), and the
    store keeps the quotes verbatim while flattening the delimiter."""
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    terms = [
        _term_row(search_term='"sock'),
        _term_row(search_term='12" pillow'),
        _term_row(search_term='tab\tinside'),
        _term_row(search_term='plain term'),
    ]
    # write_tsv (raw join) cannot express a quoted cell; write the
    # task file with csv the way a well-formed TSV is written.
    buf = io.StringIO()
    w = csv.writer(buf, delimiter='\t', lineterminator='\n')
    w.writerow(TASK_TERM_COLUMNS)
    for r in terms:
        w.writerow([r.get(c, '') for c in TASK_TERM_COLUMNS])
    (task.dir / 'SEARCH_TERMS.tsv').write_text(buf.getvalue(), encoding='utf-8')
    res = _sync(task, slug)
    assert res.problems == [], res.problems
    table = read_store_terms(slug)
    assert not table.error
    assert len(table.rows) == 4
    got = [r['search_term'] for r in table.rows]
    assert got == [
        '"sock',
        '12" pillow',
        'tab inside',  # a cell may not carry the delimiter
        'plain term',
    ]


def test_row_breakers_are_flattened_in_store_cells():
    """Whatever a row dict carries, the STORE file never holds a
    character ``str.splitlines`` would split on (U+2028 included) —
    one row stays one row when it is read back."""
    text = ads_store_tables.write_tsv(
        Path('SEARCH_TERMS.tsv'),
        ('search_term', 'note'),
        [
            {'search_term': 'line\u2028break', 'note': 'x'},
            {'search_term': 'ok', 'note': 'y'},
        ],
    )
    lines = text.splitlines()
    assert len(lines) == 3  # header + two rows, not more
    assert 'line break' in lines[1]


# ── corruption matrix: task-dir files ───────────────────────────────


_BAD_HEADER = 'platform\tcountry\tcampaign_id\tad_group\ttarget\n'
_TRUNCATED = '\t'.join(TASK_TARGET_COLUMNS) + '\namazon\tSA\tA1234567\tg1\n'
_GARBAGE = b'\xff\xfe\x00\x01\xbadf\x00\xed'
_COMMA = (
    ','.join(TASK_TARGET_COLUMNS)
    + '\namazon,SA,A1234567,g1,widget,exact,enabled,1.00,SAR,10,8.00,2,'
    '40.00,20,5\n'
)
_DUPLICATES = (
    '\t'.join(TASK_TARGET_COLUMNS)
    + '\n'
    + '\t'.join(_target_row()[c] for c in TASK_TARGET_COLUMNS)
    + '\n'
    + '\t'.join(_target_row()[c] for c in TASK_TARGET_COLUMNS)
    + '\n'
)
_ODD_NUMBERS = (
    '\t'.join(TASK_TARGET_COLUMNS)
    + '\n'
    + '\t'.join(
        {**_target_row(), 'bid': 'SAR 12.5', 'acos': '12.5%'}[c]
        for c in TASK_TARGET_COLUMNS
    )
    + '\n'
)
_NO_LOCATING = (
    '\t'.join(TASK_TARGET_COLUMNS)
    + '\n'
    + '\t'.join(
        {**_target_row(), 'campaign_id': ''}[c] for c in TASK_TARGET_COLUMNS
    )
    + '\n'
    + '\t'.join(_target_row(target='gadget')[c] for c in TASK_TARGET_COLUMNS)
    + '\n'
)


@pytest.mark.parametrize(
    'name,content,expect,stored',
    [
        ('bad header', _BAD_HEADER, 'missing columns', 0),
        ('truncated mid-row', _TRUNCATED, 'too few', 1),
        ('garbage bytes', _GARBAGE, 'not UTF-8', 0),
        ('empty file', b'', 'empty', 0),
        ('comma-separated', _COMMA, 'not tab-separated', 0),
        ('duplicate rows', _DUPLICATES, 'duplicate', 1),
        ('odd numbers', _ODD_NUMBERS, 'not a number', 1),
        ('missing locating column', _NO_LOCATING, None, 1),
    ],
)
def test_a_broken_task_file_never_breaks_the_store(
    name, content, expect, stored
):
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    seed = _task(f'sync-{uuid.uuid4().hex[:8]}')
    # A campaign the broken file does not touch, so "the store table
    # is untouched" is distinguishable from "the broken row landed".
    seed.targets([_target_row(campaign_id='A9999999', target='seeded')])
    _sync(seed, slug)
    before = read_store_targets(slug).rows

    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    path = task.dir / 'TARGETS.tsv'
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding='utf-8')
    res = _sync(task, slug)  # must not raise
    table = read_store_targets(slug)
    assert not table.error
    if expect is None:
        assert res.problems == [], res.problems
        assert res.rows_skipped == 1
    else:
        assert any(expect in p for p in res.problems), res.problems
        if not stored:
            # An unusable file leaves the store table untouched.
            assert table.rows == before
    assert len(table.rows) == 1 + stored


def test_a_broken_search_terms_file_names_itself():
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row()])
    (task.dir / 'SEARCH_TERMS.tsv').write_text(
        'ad_group\tsearch_term\n', encoding='utf-8'
    )
    res = _sync(task, slug)
    assert any(
        'SEARCH_TERMS.tsv' in p and 'missing columns' in p for p in res.problems
    ), res.problems
    assert read_store_targets(slug).rows  # the good half still landed
    assert not (store_ads_dir(slug) / STORE_TERMS_FILE).exists()


# ── corruption matrix: store tables ─────────────────────────────────


@pytest.mark.parametrize(
    'name', [STORE_TARGETS_FILE, STORE_TERMS_FILE, CHANGE_LOG_FILE]
)
def test_a_corrupt_store_table_is_rebuilt(name):
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    seed = _task(f'sync-{uuid.uuid4().hex[:8]}')
    seed.targets([_target_row()])
    seed.terms([_term_row()])
    seed.execution([_logged()])
    _sync(seed, slug)
    (store_ads_dir(slug) / name).write_bytes(b'\xff\xfe garbage \x00')
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row(bid='2.00')])
    task.terms([_term_row()])
    task.execution([_logged(to_bid='1.80')])
    res = _sync(task, slug)
    assert res.problems == [] or all('unreadable' in p for p in res.problems), (
        res.problems
    )
    assert not read_store_targets(slug).error
    assert read_store_targets(slug).rows[0]['bid'] in ('1.80', '2.00')
    assert not read_store_terms(slug).error
    assert not read_change_log(slug).error


@pytest.mark.parametrize('name', [STORE_TARGETS_FILE, CHANGE_LOG_FILE])
def test_a_deleted_store_table_is_recreated(name):
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    seed = _task(f'sync-{uuid.uuid4().hex[:8]}')
    seed.targets([_target_row()])
    seed.execution([_logged()])
    _sync(seed, slug)
    (store_ads_dir(slug) / name).unlink()
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row()])
    task.execution([_logged()])
    _sync(task, slug)
    assert (store_ads_dir(slug) / name).is_file()
    assert not read_store_targets(slug).error
    assert not read_change_log(slug).error


# ── crash mid-write ─────────────────────────────────────────────────


def test_a_crash_mid_write_leaves_the_old_table_intact(monkeypatch):
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    seed = _task(f'sync-{uuid.uuid4().hex[:8]}')
    seed.targets([_target_row()])
    _sync(seed, slug)
    old = (store_ads_dir(slug) / STORE_TARGETS_FILE).read_bytes()

    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([_target_row(bid='9.99')])

    def _boom(*_a, **_kw):
        raise OSError('disk went away')

    monkeypatch.setattr(ads_store_tables.os, 'replace', _boom)
    res = _sync(task, slug)
    assert res.problems and 'failed' in res.problems[0]
    # The old table is intact and no temp file was left behind.
    assert (store_ads_dir(slug) / STORE_TARGETS_FILE).read_bytes() == old
    # A stray temp file (as a real crash could leave) is swept and the
    # next sync succeeds.
    monkeypatch.undo()
    stray = store_ads_dir(slug) / f'.{STORE_TARGETS_FILE}.tmpXYZ'
    stray.write_text('half a table', encoding='utf-8')
    res = _sync(task, slug)
    assert res.problems == []
    assert not stray.exists()
    assert read_store_targets(slug).rows[0]['bid'] == '9.99'


# ── concurrency ─────────────────────────────────────────────────────


def test_two_threads_syncing_one_store_both_land(monkeypatch):
    """Two syncs for one store, on different campaigns, in threads.

    Deterministic by construction: the store read is slowed so both
    threads sit inside the read window at once — without the per-store
    lock the second write would be based on the table as it was before
    the first write, and one campaign would be lost.
    """
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    tasks = [_task(f'sync-{uuid.uuid4().hex[:8]}') for _ in range(2)]
    tasks[0].targets([_target_row()])
    tasks[1].targets([_target_row(campaign_id='A7654321', target='gadget')])
    real_read = ads_store_tables.read_store_table

    def _slow_read(*args, **kw):
        time.sleep(0.05)
        return real_read(*args, **kw)

    monkeypatch.setattr(ads_store_tables, 'read_store_table', _slow_read)
    results = [None, None]

    def run(i):
        results[i] = _sync(tasks[i], slug)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.problems == [] for r in results), results
    cids = {r['campaign_id'] for r in read_store_targets(slug).rows}
    assert cids == {'A1234567', 'A7654321'}


# ── the write refusal's path spellings ──────────────────────────────


class TestAdsWriteRefusal:
    """No spelling of the request reaches the server-owned dir."""

    def _paths(self, tmp_path):
        (tmp_path / 'store-data' / 'acme' / 'ads').mkdir(parents=True)
        (tmp_path / 'store-data' / 'acme' / 'reports').mkdir(parents=True)
        return WorkspacePaths(tmp_path)

    def test_plain_path_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match='sync_ad_tables'):
            self._paths(tmp_path).reject_ads_write(
                'store-data/acme/ads/anything.tsv'
            )

    def test_dot_prefix_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match='sync_ad_tables'):
            self._paths(tmp_path).reject_ads_write(
                './store-data/acme/ads/anything.tsv'
            )

    def test_traversal_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match='sync_ad_tables'):
            self._paths(tmp_path).reject_ads_write(
                'knowledge/../store-data/acme/ads/anything.tsv'
            )

    def test_doubled_separators_are_refused(self, tmp_path):
        with pytest.raises(ValueError, match='sync_ad_tables'):
            self._paths(tmp_path).reject_ads_write(
                'store-data//acme//ads/anything.tsv'
            )

    def test_mixed_case_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match='sync_ad_tables'):
            self._paths(tmp_path).reject_ads_write(
                'Store-Data/acme/ADS/anything.tsv'
            )

    def test_a_symlink_into_the_dir_is_refused(self, tmp_path):
        paths = self._paths(tmp_path)
        (tmp_path / 'scratch').symlink_to(
            tmp_path / 'store-data' / 'acme' / 'ads'
        )
        with pytest.raises(ValueError, match='sync_ad_tables'):
            paths.reject_ads_write('scratch/anything.tsv')

    def test_a_sibling_outside_ads_is_allowed(self, tmp_path):
        self._paths(tmp_path).reject_ads_write(
            'store-data/acme/reports/2026-05/x.tsv'
        )


def test_duplicate_entities_collapse_to_the_last_row():
    """One row per ad entity: the console lists each target once, so a
    duplicate is a capture artefact — the LAST row in file order wins.
    Search terms keep every row (per-day exports legitimately repeat
    a key)."""
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.targets([
        _target_row(bid='1.00'),
        _target_row(bid='2.00'),  # same entity, later row
        _target_row(bid='3.00', clicks='99'),  # still the same entity
    ])
    task.terms([
        _term_row(spend='1.00'),
        _term_row(spend='2.00'),  # same key, different spend: both kept
    ])
    res = _sync(task, slug)
    assert res.problems == [], res.problems
    targets = read_store_targets(slug).rows
    assert len(targets) == 1
    assert targets[0]['bid'] == '3.00'  # the last row won
    assert targets[0]['clicks'] == '99'
    terms = read_store_terms(slug).rows
    assert len(terms) == 2
    assert {t['spend'] for t in terms} == {'1.00', '2.00'}


def test_the_store_terms_table_carries_no_bookkeeping():
    """The window/read time/task sit on the campaign's TARGETS rows;
    repeating them on ~150k term rows of a big store costs megabytes."""
    slug = f'acme-{uuid.uuid4().hex[:8]}'
    task = _task(f'sync-{uuid.uuid4().hex[:8]}')
    task.campaigns([_campaign_row('A1234567')])
    task.targets([_target_row()])
    task.terms([_term_row()])
    _sync(task, slug)
    text = (store_ads_dir(slug) / STORE_TERMS_FILE).read_text(encoding='utf-8')
    header = text.splitlines()[0].split('\t')
    assert header == list(TASK_TERM_COLUMNS)
    for gone in ('window_start', 'read_at', 'task_id'):
        assert gone not in header
    # TARGETS keeps the bookkeeping, at seconds precision.
    targets = read_store_targets(slug).rows[0]
    assert targets['read_at'].endswith('Z') and '.' not in targets['read_at']
    assert len(targets['read_at']) == len('YYYY-MM-DDTHH:MM:SSZ')
