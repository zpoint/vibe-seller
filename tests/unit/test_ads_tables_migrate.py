"""The one-time ads-tables migration, on a synthetic long-lived home.

Every store, path shape and header oddity the real installs showed:
contract files at the root and in dated dirs, ``archive/`` snapshots,
``ads-audit/<date>/blocks/``, the legacy ``stores/<slug>/ads`` tree,
Chinese headers, ``#`` comment first lines, raw console exports,
corrupt bytes — and the ``reviews/`` / ``reports/`` trees that must
survive byte-identical. All ids and figures are placeholders.
"""

import os
from pathlib import Path
import time

import pytest

from app.ads_store_tables import write_tsv
from app.ai.stop_gates.ad_tables import (
    CHANGE_LOG_COLUMNS,
    CHANGE_LOG_FILE,
    STORE_TARGET_COLUMNS,
    STORE_TARGETS_FILE,
    STORE_TERM_COLUMNS,
    STORE_TERMS_FILE,
    read_table,
)
from app.workspace import ads_tables_migrate as mig

pytestmark = pytest.mark.unit

# The legacy per-campaign headers (with the retired applied_* columns).
OLD_TARGETING = (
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
    'applied_action',
    'applied_at',
    'previous_bid',
)
OLD_TERMS = (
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
    'applied_action',
    'applied_at',
    'previous_bid',
)


def write_file(path: Path, columns, rows: list[dict]) -> Path:
    """Write a legacy per-campaign TSV to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(write_tsv(path, columns, rows), encoding='utf-8')
    return path


def _target_row(**kw) -> dict:
    row = {c: '' for c in OLD_TARGETING}
    row.update({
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
    })
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _term_row(**kw) -> dict:
    row = {c: '' for c in OLD_TERMS}
    row.update({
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
    })
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _age(path: Path, days: float) -> None:
    when = time.time() - days * 86400
    os.utime(path, (when, when))


class Home:
    """A synthetic VIBE home built for one test."""

    def __init__(self, root: Path):
        self.root = root
        self.counter = 0

    def slug(self) -> str:
        self.counter += 1
        return f'acme-{self.counter}'

    def ads(self, slug: str) -> Path:
        return self.root / 'store-data' / slug / 'ads'

    def legacy_ads(self, slug: str) -> Path:
        return self.root / 'stores' / slug / 'ads'

    def campaign(
        self,
        slug: str,
        cid: str,
        targeting: list[dict],
        terms: list[dict],
        *,
        platform: str = 'amazon',
        country: str = 'SA',
        days_old: float = 10.0,
        subdir: str = '',
        legacy: bool = False,
    ) -> tuple[Path, Path]:
        base = self.legacy_ads(slug) if legacy else self.ads(slug)
        d = base / platform / country / subdir
        t = write_file(d / f'{cid}.tsv', OLD_TARGETING, targeting)
        s = write_file(d / f'{cid}.searchterms.tsv', OLD_TERMS, terms)
        for p in (t, s):
            _age(p, days_old)
        return t, s


@pytest.fixture
def home(tmp_path) -> Home:
    return Home(tmp_path)


def _count_and_bytes(path: Path) -> tuple[int, int]:
    files = bytes_ = 0
    if not path.exists():
        return 0, 0
    for f in path.rglob('*'):
        if f.is_file():
            files += 1
            bytes_ += f.stat().st_size
    return files, bytes_


def test_the_migration_builds_tables_and_frees_the_files(home, caplog):
    slug_a = home.slug()
    # Root contract files, plus a dated copy and an archive snapshot
    # of the same campaign — the newest mtime wins.
    old_row = _target_row(bid='0.80')
    new_row = _target_row(
        bid='1.00',
        applied_action='raise',
        applied_at='2026-11-20T00:00:00+00:00',
        previous_bid='0.80',
    )
    t_new, s_new = home.campaign(
        slug_a, 'A1234567', [new_row], [_term_row()], days_old=1
    )
    t_old, _ = home.campaign(
        slug_a,
        'A1234567',
        [old_row],
        [_term_row(search_term='stale')],
        days_old=90,
        subdir='2026-05',
    )
    home.campaign(
        slug_a,
        'A1234567',
        [_target_row(bid='0.50')],
        [],
        days_old=120,
        subdir='archive/phase4a',
    )
    home.campaign(
        slug_a,
        'A7654321',
        [_target_row(target='gadget')],
        [],
        days_old=5,
    )
    # ads-audit blocks, odd headers, a corrupt file — all dropped.
    blocks = home.ads(slug_a) / 'ads-audit' / '2026-09' / 'blocks'
    write_file(blocks / 'b1.tsv', OLD_TARGETING, [_target_row()])
    write_file(
        home.ads(slug_a) / 'zh.tsv',
        ('广告组', '关键词'),
        [{'广告组': 'g1', '关键词': 'widget'}],
    )
    (home.ads(slug_a) / 'comment.tsv').write_text(
        '# a console export\nnot\theader\n', encoding='utf-8'
    )
    (home.ads(slug_a) / 'broken.tsv').write_bytes(b'\xff\xfe garbage')
    # reviews and monthly reports survive untouched.
    reviews = home.root / 'store-data' / slug_a / 'reviews'
    reviews.mkdir(parents=True)
    (reviews / 'B0EXAMPLE1.json').write_text('{"stars": 5}', encoding='utf-8')
    reports = home.root / 'store-data' / slug_a / 'reports' / '2026-05'
    reports.mkdir(parents=True)
    (reports / 'run.xlsx').write_bytes(b'xlsx-bytes')

    # A second store living entirely in the legacy tree.
    slug_b = home.slug()
    home.campaign(
        slug_b,
        'C_EXAMPLE01',
        [
            _target_row(
                target='noon term',
                applied_action='lower',
                applied_at='2026-11-01T00:00:00+00:00',
                previous_bid='1.20',
                bid='1.00',
            )
        ],
        [_term_row(search_term='noon query')],
        platform='noon',
        country='AE',
        days_old=3,
        legacy=True,
    )

    before_files, before_bytes = _count_and_bytes(home.root / 'store-data')
    with caplog.at_level('INFO', logger='app.workspace.ads_tables_migrate'):
        mig.run_if_needed(home.root)

    # Store A: newest-per-campaign rows, applied_* folded into CHANGE_LOG.
    targets = read_store_targets_for(home, slug_a)
    assert len(targets.rows) == 2
    by_cid = {r['campaign_id']: r for r in targets.rows}
    assert by_cid['A1234567']['bid'] == '1.00'  # the newest file won
    assert by_cid['A1234567']['read_at']  # the winning file's mtime
    assert by_cid['A1234567']['task_id'] == ''
    assert by_cid['A7654321']['target'] == 'gadget'
    terms = read_store_terms_for(home, slug_a)
    assert [r['search_term'] for r in terms.rows] == ['widget buy']
    log = read_change_log_for(home, slug_a)
    assert len(log.rows) == 1
    row = log.rows[0]
    assert row['action'] == 'raise' and row['from_bid'] == '0.80'
    assert row['to_bid'] == '1.00' and row['task_id'] == ''

    # Store B: the legacy tree was folded in and removed.
    targets_b = read_store_targets_for(home, slug_b)
    assert [r['target'] for r in targets_b.rows] == ['noon term']
    assert (targets_b.rows[0]['platform'], targets_b.rows[0]['country']) == (
        'noon',
        'AE',
    )
    log_b = read_change_log_for(home, slug_b)
    assert [r['to_bid'] for r in log_b.rows] == ['1.00']
    assert not home.legacy_ads(slug_b).exists()

    # The ads dirs hold exactly the three tables.
    for slug in (slug_a, slug_b):
        assert sorted(p.name for p in home.ads(slug).iterdir()) == [
            'CHANGE_LOG.tsv',
            'SEARCH_TERMS.tsv',
            'TARGETS.tsv',
        ]
    assert not (home.ads(slug_a) / 'ads-audit').exists()

    # reviews/ and reports/ are byte-identical.
    assert (reviews / 'B0EXAMPLE1.json').read_text(
        encoding='utf-8'
    ) == '{"stars": 5}'
    assert (reports / 'run.xlsx').read_bytes() == b'xlsx-bytes'

    # The file count and bytes under store-data/ actually dropped.
    after_files, after_bytes = _count_and_bytes(home.root / 'store-data')
    assert after_files < before_files
    assert after_bytes < before_bytes

    # One INFO line per store, and the marker is in place.
    assert (
        len([r for r in caplog.records if 'ads tables migration' in r.message])
        == 2
    )
    assert (home.root / mig.MARKER_NAME).read_text(
        encoding='utf-8'
    ).strip() == '1'


def read_store_targets_for(home, slug):
    return read_table(home.ads(slug) / STORE_TARGETS_FILE, STORE_TARGET_COLUMNS)


def read_store_terms_for(home, slug):
    return read_table(home.ads(slug) / STORE_TERMS_FILE, STORE_TERM_COLUMNS)


def read_change_log_for(home, slug):
    return read_table(home.ads(slug) / CHANGE_LOG_FILE, CHANGE_LOG_COLUMNS)


def test_a_rerun_is_a_noop_and_idempotent_without_the_marker(home):
    slug = home.slug()
    home.campaign(slug, 'A1234567', [_target_row()], [_term_row()], days_old=10)
    mig.run_if_needed(home.root)
    first = {p: p.read_bytes() for p in sorted(home.ads(slug).iterdir())}
    # Marker present: a rerun touches nothing.
    mig.run_if_needed(home.root)
    assert {
        p: p.read_bytes() for p in sorted(home.ads(slug).iterdir())
    } == first
    # Even with the marker deleted, the tables are already the truth:
    # the run changes nothing (the old files are gone).
    (home.root / mig.MARKER_NAME).unlink()
    mig.run_if_needed(home.root)
    assert {
        p: p.read_bytes() for p in sorted(home.ads(slug).iterdir())
    } == first


def test_verification_failure_deletes_nothing_and_writes_no_marker(
    home, monkeypatch
):
    slug = home.slug()
    t, s = home.campaign(
        slug, 'A1234567', [_target_row()], [_term_row()], days_old=10
    )

    def _boom(*_a, **_kw):
        raise ValueError('read-back failed')

    monkeypatch.setattr(mig, '_verify', _boom)
    with pytest.raises(ValueError):
        mig._migrate_store(home.root, slug)
    # Nothing deleted (the old files are all still there), no marker;
    # the next boot retries.
    assert t.exists() and s.exists()
    assert (home.ads(slug) / 'amazon' / 'SA').is_dir()
    assert not (home.root / mig.MARKER_NAME).exists()
    monkeypatch.undo()
    mig.run_if_needed(home.root)
    assert (home.root / mig.MARKER_NAME).read_text(
        encoding='utf-8'
    ).strip() == '1'


def test_pre_existing_new_format_tables_win(home):
    slug = home.slug()
    # A new-format task synced first: the store table already holds
    # campaign A1234567 with fresh rows.
    synced = [
        {
            'platform': 'amazon',
            'country': 'SA',
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'state': 'enabled',
            'bid': '9.99',
            'currency': 'SAR',
            'clicks': '1',
            'spend': '1.00',
            'orders': '1',
            'sales': '5.00',
            'acos': '20',
            'roas': '5',
            'window_start': '2026-11-25',
            'window_end': '2026-12-01',
            'read_at': '2026-12-01T00:00:00+00:00',
            'task_id': 'synced-task',
        }
    ]
    home.ads(slug).mkdir(parents=True, exist_ok=True)
    (home.ads(slug) / STORE_TARGETS_FILE).write_text(
        write_tsv(
            home.ads(slug) / STORE_TARGETS_FILE,
            STORE_TARGET_COLUMNS,
            synced,
        ),
        encoding='utf-8',
    )
    # The old per-campaign file for the SAME campaign says 1.00 — it
    # loses — and one for a campaign the table does not hold — added.
    home.campaign(slug, 'A1234567', [_target_row(bid='1.00')], [], days_old=2)
    home.campaign(
        slug, 'A7654321', [_target_row(target='gadget')], [], days_old=2
    )
    mig.run_if_needed(home.root)
    rows = {
        r['campaign_id']: r for r in read_store_targets_for(home, slug).rows
    }
    assert rows['A1234567']['bid'] == '9.99'
    assert rows['A1234567']['task_id'] == 'synced-task'
    assert rows['A7654321']['bid'] == '1.00'
    assert rows['A7654321']['task_id'] == ''


def test_a_store_with_only_ads_audit_gets_no_tables(home):
    """No ads tree at all: the improvised ads-audit/ goes, and no
    empty tables are created for a store that never had ad data."""
    slug = home.slug()
    blocks = home.root / 'store-data' / slug / 'ads-audit' / 'b' / 'x.tsv'
    blocks.parent.mkdir(parents=True)
    blocks.write_text('junk', encoding='utf-8')
    reviews = home.root / 'store-data' / slug / 'reviews'
    reviews.mkdir(parents=True)
    (reviews / 'B0EXAMPLE1.json').write_text('{"stars": 5}', encoding='utf-8')
    mig.run_if_needed(home.root)
    assert not (home.ads(slug)).exists()  # no ads dir, no tables
    assert not (home.root / 'store-data' / slug / 'ads-audit').exists()
    assert (reviews / 'B0EXAMPLE1.json').exists()


def test_a_store_with_no_ads_artifacts_is_untouched(home):
    slug = home.slug()
    reports = home.root / 'store-data' / slug / 'reports' / '2026-05'
    reports.mkdir(parents=True)
    (reports / 'run.xlsx').write_bytes(b'xlsx')
    mig.run_if_needed(home.root)
    assert not (home.ads(slug)).exists()
    assert (reports / 'run.xlsx').exists()


def test_a_legacy_tree_with_no_parseable_rows_still_gets_tables(home):
    """An ads tree that exists but holds nothing readable still ends
    with the three (header-only) tables and its old files deleted."""
    slug = home.slug()
    junk = home.ads(slug) / 'amazon' / 'SA'
    junk.mkdir(parents=True)
    (junk / 'A1234567.tsv').write_text('a\tb\n1\t2\n', encoding='utf-8')
    mig.run_if_needed(home.root)
    assert sorted(p.name for p in home.ads(slug).iterdir()) == [
        'CHANGE_LOG.tsv',
        'SEARCH_TERMS.tsv',
        'TARGETS.tsv',
    ]
    assert list(read_store_targets_for(home, slug).rows) == []
    assert not junk.exists()


def test_an_empty_ads_skeleton_gets_no_tables(home):
    """Store creation and old runs leave empty ``ads/`` dir trees
    behind; dirs with no files are not data, so no tables."""
    slug = home.slug()
    (home.ads(slug) / 'amazon' / 'SA').mkdir(parents=True)
    mig.run_if_needed(home.root)
    assert not any(f for f in home.ads(slug).rglob('*') if f.is_file())


def test_duplicate_entities_collapse_to_the_last_row(home):
    """Same rule as the sync: one row per target of a campaign, the
    LAST row in file order wins; search terms keep every row."""
    slug = home.slug()
    home.campaign(
        slug,
        'A1234567',
        [
            _target_row(bid='1.00'),
            _target_row(bid='2.00'),
        ],
        [
            _term_row(spend='1.00'),
            _term_row(spend='2.00'),
        ],
        days_old=10,
    )
    mig.run_if_needed(home.root)
    targets = read_store_targets_for(home, slug).rows
    assert len(targets) == 1 and targets[0]['bid'] == '2.00'
    terms = read_store_terms_for(home, slug).rows
    assert len(terms) == 2
