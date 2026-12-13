"""Unit tests for the amazon-ads skill's scripts/ads_tsv.py validator.

The validator exists so an agent checks its TSVs in one round instead
of a tail of hand-rolled reads. These pin the two invariants that make
it trustworthy:

* **It judges the server's contract, not a paraphrase of it** — the
  column tuples are asserted equal to ``app.ai.stop_gates.ad_tables``
  (the definitions the server reads), so a contract change here fails
  this test until the validator follows.
* **Every problem class it names is one the server refuses or repairs**
  — a missing column, a non-tab file, a non-plain number, a mistyped
  action, a bid that moves the other way. A validator that stayed
  quiet on any of them would green-light exactly the round-trip the
  server then refuses.

All test data is fabricated — no real store, brand, campaign or SKU
values appear in this file.
"""

import importlib.util
from pathlib import Path
import sys

import pytest

from app.ads_store_tables import write_tsv
from app.ai.stop_gates import ad_tables

pytestmark = pytest.mark.unit

_SKILL_PATH = (
    Path(__file__).resolve().parents[2]
    / 'app'
    / 'skills_v2'
    / 'amazon-ads'
    / 'scripts'
    / 'ads_tsv.py'
)

_spec = importlib.util.spec_from_file_location('ads_tsv', _SKILL_PATH)
ads_tsv = importlib.util.module_from_spec(_spec)
sys.modules.setdefault('ads_tsv', ads_tsv)
_spec.loader.exec_module(ads_tsv)


def _tsv(columns, rows) -> str:
    lines = ['\t'.join(columns)]
    lines += ['\t'.join(str(r.get(c, '')) for c in columns) for r in rows]
    return '\n'.join(lines) + '\n'


def _write(tmp_path, name, text) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return path


@pytest.mark.parametrize(
    ('validator', 'server'),
    [
        ('CAMPAIGN_COLUMNS', 'CAMPAIGN_COLUMNS'),
        ('TARGET_COLUMNS', 'TASK_TARGET_COLUMNS'),
        ('TERM_COLUMNS', 'TASK_TERM_COLUMNS'),
        ('CHANGE_COLUMNS', 'CHANGE_COLUMNS'),
        ('EXECUTION_COLUMNS', 'EXECUTION_COLUMNS'),
    ],
)
def test_columns_match_the_servers_contract(validator, server):
    """The validator names exactly the columns the server reads — a
    contract change on either side must fail here, not in a task."""
    assert getattr(ads_tsv, validator) == getattr(ad_tables, server)


def test_clean_files_validate(tmp_path):
    """One clean row per table — the shapes an audit actually writes."""
    files = [
        _write(
            tmp_path,
            'CAMPAIGNS.tsv',
            _tsv(
                ads_tsv.CAMPAIGN_COLUMNS,
                [
                    {
                        'platform': 'amazon',
                        'country': 'US',
                        'campaign_id': 'A1234567',
                        'name': 'widget-006 manual',
                        'type': 'manual',
                        'state': 'live',
                        'currency': 'USD',
                        'window_start': '2026-11-07',
                        'window_end': '2026-12-06',
                        'spend': '200.00',
                        'clicks': '200',
                        'orders': '20',
                        'sales': '600.00',
                        'drill_status': 'drilled',
                        'note': '',
                    }
                ],
            ),
        ),
        _write(
            tmp_path,
            'TARGETS.tsv',
            _tsv(
                ads_tsv.TARGET_COLUMNS,
                [
                    {
                        'platform': 'amazon',
                        'country': 'US',
                        'campaign_id': 'A1234567',
                        'ad_group': '',
                        'target': 'widget red',
                        'match_type': 'exact',
                        'state': 'enabled',
                        'bid': '1.50',
                        'currency': 'USD',
                        'clicks': '100',
                        'spend': '120.00',
                        'orders': '12',
                        'sales': '360.00',
                        'acos': '33.33',
                        'roas': '3.00',
                    }
                ],
            ),
        ),
        _write(
            tmp_path,
            'SEARCH_TERMS.tsv',
            _tsv(
                ads_tsv.TERM_COLUMNS,
                [
                    {
                        'platform': 'amazon',
                        'country': 'US',
                        'campaign_id': 'A1234567',
                        'ad_group': '',
                        'search_term': 'red widget',
                        'source_target': 'widget red',
                        'match_type': 'exact',
                        'currency': 'USD',
                        'clicks': '60',
                        'spend': '72.00',
                        'orders': '8',
                        'sales': '240.00',
                        'roas': '3.33',
                    }
                ],
            ),
        ),
        _write(
            tmp_path,
            'CHANGES.tsv',
            _tsv(
                ads_tsv.CHANGE_COLUMNS,
                [
                    {
                        'platform': 'amazon',
                        'country': 'US',
                        'campaign_id': 'A1234567',
                        'ad_group': '',
                        'target': 'widget red',
                        'match_type': 'exact',
                        'action': 'lower',
                        'current_bid': '1.50',
                        'target_bid': '1.35',
                        'acos': '33.33',
                        'roas': '3.00',
                        'cpc': '1.20',
                        'reason': 'ACOS above target',
                    }
                ],
            ),
        ),
        _write(
            tmp_path,
            'EXECUTION_LOG.tsv',
            _tsv(
                ads_tsv.EXECUTION_COLUMNS,
                [
                    {
                        'campaign_id': 'A1234567',
                        'ad_group': '',
                        'target': 'widget red',
                        'match_type': 'exact',
                        'action': 'lower',
                        'from_bid': '1.50',
                        'to_bid': '1.35',
                        'applied_at': '2026-12-13T12:00:00Z',
                    }
                ],
            ),
        ),
    ]
    for f in files:
        assert ads_tsv.validate(f) == [], f


def test_a_round_trip_through_the_servers_writer(tmp_path):
    """Files the server's own serializer writes from row dicts — the
    way a sync-capable task produces them — validate clean."""
    rows = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': 'A1234567',
            'ad_group': '',
            'target': 'widget blue',
            'match_type': 'exact',
            'action': 'hold',
            'current_bid': '1.00',
            'target_bid': '',
            'acos': '33.33',
            'roas': '3.00',
            'cpc': '0.80',
            'reason': 'inside cooldown',
        }
    ]
    path = tmp_path / 'CHANGES.tsv'
    path.write_text(
        write_tsv(path, ads_tsv.CHANGE_COLUMNS, rows), encoding='utf-8'
    )
    assert ads_tsv.validate(path) == []


def test_a_missing_column_is_named(tmp_path):
    path = _write(
        tmp_path,
        'CAMPAIGNS.tsv',
        'platform\tcountry\tcampaign_id\namazon\tUS\tA1234567\n',
    )
    problems = ads_tsv.validate(path)
    assert any('missing columns' in p for p in problems), problems
    assert any('drill_status' in p for p in problems), problems


def test_a_pipe_delimited_file_is_refused(tmp_path):
    path = _write(
        tmp_path, 'TARGETS.tsv', 'platform|country|campaign_id\na|b|c\n'
    )
    assert any('not tab-separated' in p for p in ads_tsv.validate(path))


def test_a_currency_in_a_number_column_is_flagged(tmp_path):
    path = _write(
        tmp_path,
        'TARGETS.tsv',
        _tsv(
            ads_tsv.TARGET_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'ad_group': '',
                    'target': 'widget red',
                    'match_type': 'exact',
                    'state': 'enabled',
                    'bid': '1.50',
                    'currency': 'USD',
                    'clicks': '100',
                    'spend': 'SAR 120.00',
                    'orders': '12',
                    'sales': '360.00',
                    'acos': '33.33',
                    'roas': '3.00',
                }
            ],
        ),
    )
    problems = ads_tsv.validate(path)
    assert any('spend=' in p and 'not a number' in p for p in problems), (
        problems
    )


def test_a_decorated_number_is_flagged_as_not_plain(tmp_path):
    """``12.5%`` and ``1,234`` read through the server's tolerant
    parser, but the contract says plain — the validator says so too."""
    path = _write(
        tmp_path,
        'TARGETS.tsv',
        _tsv(
            ads_tsv.TARGET_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'ad_group': '',
                    'target': 'widget red',
                    'match_type': 'exact',
                    'state': 'enabled',
                    'bid': '1.50',
                    'currency': 'USD',
                    'clicks': '100',
                    'spend': '120.00',
                    'orders': '12',
                    'sales': '360.00',
                    'acos': '33.3%',
                    'roas': '3.00',
                }
            ],
        ),
    )
    assert any('not plain' in p for p in ads_tsv.validate(path))


def test_a_mistyped_action_is_refused(tmp_path):
    path = _write(
        tmp_path,
        'CHANGES.tsv',
        _tsv(
            ads_tsv.CHANGE_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'ad_group': '',
                    'target': 'widget red',
                    'match_type': 'exact',
                    'action': 'lowr',
                    'current_bid': '1.50',
                    'target_bid': '1.35',
                    'acos': '33.33',
                    'roas': '3.00',
                    'cpc': '1.20',
                    'reason': '',
                }
            ],
        ),
    )
    assert any('action' in p for p in ads_tsv.validate(path))


def test_a_bid_change_without_target_bid_is_refused(tmp_path):
    row = {
        'platform': 'amazon',
        'country': 'US',
        'campaign_id': 'A1234567',
        'ad_group': '',
        'target': 'widget red',
        'match_type': 'exact',
        'action': 'lower',
        'current_bid': '1.50',
        'target_bid': '',
        'acos': '33.33',
        'roas': '3.00',
        'cpc': '1.20',
        'reason': '',
    }
    path = _write(tmp_path, 'CHANGES.tsv', _tsv(ads_tsv.CHANGE_COLUMNS, [row]))
    assert any('without a target_bid' in p for p in ads_tsv.validate(path))


def test_a_bid_change_that_goes_the_other_way_is_refused(tmp_path):
    """A ``lower`` to a higher bid is the live ``1.30 -> 11.3`` class."""
    row = {
        'platform': 'amazon',
        'country': 'US',
        'campaign_id': 'A1234567',
        'ad_group': '',
        'target': 'widget red',
        'match_type': 'exact',
        'action': 'lower',
        'current_bid': '1.30',
        'target_bid': '11.3',
        'acos': '33.33',
        'roas': '3.00',
        'cpc': '1.20',
        'reason': '',
    }
    path = _write(tmp_path, 'CHANGES.tsv', _tsv(ads_tsv.CHANGE_COLUMNS, [row]))
    assert any('goes the other way' in p for p in ads_tsv.validate(path))


def test_a_short_row_is_flagged(tmp_path):
    text = (
        '\t'.join(ads_tsv.TARGET_COLUMNS)
        + '\namazon\tUS\tA1234567\n'  # 3 cells for 15 columns
    )
    path = _write(tmp_path, 'TARGETS.tsv', text)
    assert any('cell(s) for' in p for p in ads_tsv.validate(path))


def test_an_unknown_drill_status_is_refused(tmp_path):
    path = _write(
        tmp_path,
        'CAMPAIGNS.tsv',
        _tsv(
            ads_tsv.CAMPAIGN_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'name': 'widget-006 manual',
                    'type': 'manual',
                    'state': 'live',
                    'currency': 'USD',
                    'window_start': '2026-11-07',
                    'window_end': '2026-12-06',
                    'spend': '200.00',
                    'clicks': '200',
                    'orders': '20',
                    'sales': '600.00',
                    'drill_status': 'done',
                    'note': '',
                }
            ],
        ),
    )
    assert any('drill_status' in p for p in ads_tsv.validate(path))


def test_a_wrongly_shaped_window_date_is_refused(tmp_path):
    path = _write(
        tmp_path,
        'CAMPAIGNS.tsv',
        _tsv(
            ads_tsv.CAMPAIGN_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'name': 'widget-006 manual',
                    'type': 'manual',
                    'state': 'live',
                    'currency': 'USD',
                    'window_start': 'Nov 7',
                    'window_end': '2026-12-06',
                    'spend': '200.00',
                    'clicks': '200',
                    'orders': '20',
                    'sales': '600.00',
                    'drill_status': 'drilled',
                    'note': '',
                }
            ],
        ),
    )
    assert any('window_start' in p for p in ads_tsv.validate(path))


def test_a_file_outside_the_contract_is_refused(tmp_path):
    path = _write(tmp_path, 'notes.md', '# notes\n')
    assert any('not one of' in p for p in ads_tsv.validate(path))


def test_a_missing_file_is_reported_not_raised(tmp_path):
    assert any(
        'does not exist' in p for p in ads_tsv.validate(tmp_path / 'X.tsv')
    ) or any('not one of' in p for p in ads_tsv.validate(tmp_path / 'X.tsv'))


def test_the_cli_exit_code_and_output(tmp_path, capsys):
    good = _write(
        tmp_path,
        'CHANGES.tsv',
        _tsv(
            ads_tsv.CHANGE_COLUMNS,
            [
                {
                    'platform': 'amazon',
                    'country': 'US',
                    'campaign_id': 'A1234567',
                    'ad_group': '',
                    'target': 'widget red',
                    'match_type': 'exact',
                    'action': 'hold',
                    'current_bid': '1.50',
                    'target_bid': '',
                    'acos': '33.33',
                    'roas': '3.00',
                    'cpc': '1.20',
                    'reason': '',
                }
            ],
        ),
    )
    bad = _write(tmp_path, 'TARGETS.tsv', 'platform|country\ncampaign_id\n')
    assert ads_tsv.main(['validate', str(good)]) == 0
    out = capsys.readouterr().out
    assert 'ok' in out
    assert ads_tsv.main(['validate', str(bad)]) == 1
    out = capsys.readouterr().out
    assert 'problem(s)' in out
