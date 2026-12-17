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


# ── summary: the audit's arithmetic, with provenance ────────────────
#
# The numbers an audit decides on come from the script, so the tests
# pin the three things that make it trustworthy: the threshold
# parsing PARSES EXACTLY WHAT THE SERVER PARSES (a corpus, pinned
# equal), every resolved value carries a provenance that names where
# to change it, and bad input fails loudly instead of inventing.

from app.ai.stop_gates import ad_rules  # noqa: E402

# Notes shapes the corpus runs through: the override forms the server
# accepts (plain, list item, code span, bold, dash/paren explanation,
# `=` and space spellings, trailing %) and the mentions it refuses
# (prose, unseparated trailing words). All wording is generic.
_NOTES_CORPUS = [
    '',
    'acos_no_lower: 20\n',
    '- cpc_floor_multiplier: 1.0\n',
    '`scale_roas`: 6 — our own bar\n',
    '**change_cooldown_days** = 14 (tune monthly)\n',
    'acos no lower: 30%\n',
    'reconcile_tolerance=0.2\n',
    # A mention inside prose is not a standard; unseparated words are
    # neither. Neither line moves anything.
    'we once tried noon_reconcile_floor: 0 and it failed\n'
    'acos_no_lower: 20 or so\n',
    # Duplicates: the LAST line is the standard since.
    'acos_no_lower: 20\nacos_no_lower: 30\n',
    'margin: 40 — the owner said so\n',
    '# a heading\n\nacos_no_lower: 18\n- margin: 35\n',
]


@pytest.mark.parametrize('notes', _NOTES_CORPUS)
def test_threshold_parsing_matches_the_server(notes):
    """Every rule key resolves to the same value the server's checks
    would resolve — the script and the server must never disagree."""
    got = ads_tsv.resolve_thresholds(Path('stores/x/notes.md'), notes, [])
    server = ad_rules.resolve_rules(notes)
    for key, value in server.items():
        assert got[key][0] == value, (key, notes)
    # margin is the script's own row, absent from the server's rules.
    assert got['margin'][0] == (
        35.0
        if '- margin: 35' in notes
        else 40.0
        if 'margin: 40' in notes
        else 25.0
    )


def test_the_rule_defaults_match_the_server():
    for key, value in ad_rules.DEFAULT_RULES.items():
        assert ads_tsv.THRESHOLDS[key] == value, key


def _summary_dir(tmp_path, *, targets=None, campaigns=None, terms=None):
    """A task dir with the three drilled tables (contract-shaped)."""
    campaigns = (
        campaigns
        if campaigns is not None
        else [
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
        ]
    )
    targets = (
        targets
        if targets is not None
        else [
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
            },
            {
                'platform': 'amazon',
                'country': 'US',
                'campaign_id': 'A1234567',
                'ad_group': '',
                'target': 'widget blue',
                'match_type': 'exact',
                'state': 'enabled',
                'bid': '1.00',
                'currency': 'USD',
                'clicks': '100',
                'spend': '80.00',
                'orders': '8',
                'sales': '240.00',
                'acos': '33.33',
                'roas': '3.00',
            },
        ]
    )
    terms = (
        terms
        if terms is not None
        else [
            {
                'platform': 'amazon',
                'country': 'US',
                'campaign_id': 'A1234567',
                'ad_group': '',
                'search_term': 'red widget',
                'source_target': 'widget red',
                'match_type': 'exact',
                'currency': 'USD',
                'clicks': '100',
                'spend': '120.00',
                'orders': '12',
                'sales': '360.00',
                'roas': '3.00',
            },
            {
                'platform': 'amazon',
                'country': 'US',
                'campaign_id': 'A1234567',
                'ad_group': '',
                'search_term': 'blue widget',
                'source_target': 'widget blue',
                'match_type': 'exact',
                'currency': 'USD',
                'clicks': '100',
                'spend': '80.00',
                'orders': '8',
                'sales': '240.00',
                'roas': '3.00',
            },
        ]
    )
    d = tmp_path / 'task'
    d.mkdir()
    (d / 'CAMPAIGNS.tsv').write_text(
        _tsv(ads_tsv.CAMPAIGN_COLUMNS, campaigns), encoding='utf-8'
    )
    (d / 'TARGETS.tsv').write_text(
        _tsv(ads_tsv.TARGET_COLUMNS, targets), encoding='utf-8'
    )
    (d / 'SEARCH_TERMS.tsv').write_text(
        _tsv(ads_tsv.TERM_COLUMNS, terms), encoding='utf-8'
    )
    return d


def test_defaults_when_notes_lack_a_key(tmp_path):
    d = _summary_dir(tmp_path)
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert ok
    assert 'acos_no_lower = 25  [default]' in '\n'.join(lines)
    assert 'margin = 25  [default]' in '\n'.join(lines)


def test_a_notes_override_carries_its_line(tmp_path):
    d = _summary_dir(tmp_path)
    notes = tmp_path / 'notes.md'
    notes.write_text(
        '# store notes\n\nacos_no_lower: 20\n- margin: 40 — the owner '
        'said so\n',
        encoding='utf-8',
    )
    lines, ok = ads_tsv.summary(notes, [], cwd=d)
    assert ok
    text = '\n'.join(lines)
    assert 'acos_no_lower = 20  [notes line ' in text
    assert 'margin = 40  [notes line ' in text
    assert ':3]' in text and ':4]' in text  # the real line numbers


def test_a_deleted_line_falls_back_to_the_default(tmp_path):
    """The override line removed → the default returns, provenance and
    all — a store dropping its own standard must not keep the number."""
    d = _summary_dir(tmp_path)
    notes = tmp_path / 'notes.md'
    notes.write_text('acos_no_lower: 20\n', encoding='utf-8')
    _, ok1 = ads_tsv.summary(notes, [], cwd=d)
    assert ok1
    notes.write_text('nothing about ads here\n', encoding='utf-8')
    lines, ok2 = ads_tsv.summary(notes, [], cwd=d)
    assert ok2
    assert 'acos_no_lower = 25  [default]' in '\n'.join(lines)


def test_a_task_value_beats_the_notes(tmp_path):
    d = _summary_dir(tmp_path)
    notes = tmp_path / 'notes.md'
    notes.write_text('margin: 40\n', encoding='utf-8')
    lines, ok = ads_tsv.summary(
        notes, [('margin', 50.0, 'the user said 50% this run')], cwd=d
    )
    assert ok
    text = '\n'.join(lines)
    assert 'margin = 50  [this task (the user said 50% this run)]' in text
    assert 'break-even ACOS = margin = 50%' in text


def test_a_missing_table_fails_loudly(tmp_path):
    d = _summary_dir(tmp_path)
    (d / 'SEARCH_TERMS.tsv').unlink()
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert not ok
    assert 'missing: SEARCH_TERMS.tsv' in '\n'.join(lines)


def test_a_bad_cell_fails_naming_file_line_and_column(tmp_path):
    d = _summary_dir(tmp_path)
    targets = _tsv(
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
                'clicks': 'SAR 100',
                'spend': '120.00',
                'orders': '12',
                'sales': '360.00',
                'acos': '',
                'roas': '',
            }
        ],
    )
    (d / 'TARGETS.tsv').write_text(targets, encoding='utf-8')
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert not ok
    text = '\n'.join(lines)
    assert 'TARGETS.tsv:2' in text and 'clicks' in text


def test_the_arithmetic_and_the_bid_floor(tmp_path):
    d = _summary_dir(tmp_path)
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert ok
    text = '\n'.join(lines)
    assert 'AOV (sales/orders): 30.00' in text
    # widget red: ACOS 120/360, ROAS 3, CPC 1.20, floor 1.32
    assert '\t33.3\t3.00\t1.20\t1.32' in text
    # widget blue: CPC 0.80, floor 0.88
    assert '\t0.80\t0.88' in text


def test_a_row_with_spend_and_no_clicks_has_no_floor(tmp_path):
    d = _summary_dir(
        tmp_path,
        targets=[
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
                'clicks': '',
                'spend': '120.00',
                'orders': '12',
                'sales': '360.00',
                'acos': '',
                'roas': '',
            }
        ],
    )
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert ok
    text = '\n'.join(lines)
    assert 'spend but no clicks — no CPC, so no bid floor' in text


def test_reconciliation_verdicts(tmp_path):
    # Terms cover half the targeting spend — below the 0.85 floor.
    d = _summary_dir(
        tmp_path,
        terms=[
            {
                'platform': 'amazon',
                'country': 'US',
                'campaign_id': 'A1234567',
                'ad_group': '',
                'search_term': 'red widget',
                'source_target': 'widget red',
                'match_type': 'exact',
                'currency': 'USD',
                'clicks': '50',
                'spend': '100.00',
                'orders': '6',
                'sales': '180.00',
                'roas': '1.80',
            }
        ],
    )
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert ok  # out-of-range is REPORTED, not fatal: it is a finding
    text = '\n'.join(lines)
    assert 'x0.50' in text and 'OUT OF RANGE' in text


def test_a_campaign_spend_disagreement_is_reported(tmp_path):
    campaigns = [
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
            'spend': '500.00',
            'clicks': '200',
            'orders': '20',
            'sales': '600.00',
            'drill_status': 'drilled',
            'note': '',
        }
    ]
    d = _summary_dir(tmp_path, campaigns=campaigns)
    lines, ok = ads_tsv.summary(None, [], cwd=d)
    assert ok
    assert 'DISAGREES' in '\n'.join(lines)


def test_the_cli_summary_and_exit_codes(tmp_path, capsys, monkeypatch):
    d = _summary_dir(tmp_path)
    monkeypatch.chdir(d)
    rc = ads_tsv.main([
        'summary',
        '--set',
        'margin=40',
        '--because',
        'user said 40%',
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert 'margin = 40  [this task (user said 40%)]' in out
    assert 'break-even ACOS = margin = 40%' in out
    (d / 'TARGETS.tsv').unlink()
    rc = ads_tsv.main(['summary'])
    assert rc == 1
    assert 'missing: TARGETS.tsv' in capsys.readouterr().out


def test_the_cli_summary_saves_its_output_beside_the_tsvs(
    tmp_path, capsys, monkeypatch
):
    """Every summary run saves SUMMARY.txt beside the TSVs it read,
    overwriting the previous one, with exactly the lines it printed —
    the report's numbers always have an artifact to answer from."""
    d = _summary_dir(tmp_path)
    monkeypatch.chdir(d)
    (d / 'SUMMARY.txt').write_text('from an earlier run\n', encoding='utf-8')
    rc = ads_tsv.main([
        'summary',
        '--set',
        'margin=40',
        '--because',
        'user said 40%',
    ])
    assert rc == 0
    printed = capsys.readouterr().out
    saved = (d / 'SUMMARY.txt').read_text(encoding='utf-8')
    assert saved == printed
    assert 'margin = 40  [this task (user said 40%)]' in saved
    # A failing run overwrites it too: the artifact is the latest
    # run's output, never a stale summary from before the break.
    (d / 'TARGETS.tsv').unlink()
    rc = ads_tsv.main(['summary'])
    assert rc == 1
    printed = capsys.readouterr().out
    saved = (d / 'SUMMARY.txt').read_text(encoding='utf-8')
    assert saved == printed
    assert 'missing: TARGETS.tsv' in saved


# ── the quick reference's header block cannot drift from the server ─
#
# audit-quickref.md prints the five TSV headers on one screen so an
# audit reads them once. Those lines restate the contract the server
# reads (app/ai/stop_gates/ad_tables) — a column added or renamed on
# one side and not the other would make the doc teach every audit the
# wrong shape. This parses the block out of the markdown and pins each
# line equal to the server's tuples.

_QUICKREF = (
    Path(__file__).resolve().parents[2]
    / 'app'
    / 'skills_v2'
    / 'amazon-ads'
    / 'references'
    / 'audit-quickref.md'
)


def _quickref_headers() -> dict[str, list[str]]:
    """{table name: columns} from the quick reference's code block."""
    text = _QUICKREF.read_text(encoding='utf-8')
    block = text.split('## Quick reference', 1)[1].split('```', 2)[1]
    out: dict[str, list[str]] = {}
    for line in block.strip().splitlines():
        name, _, columns = line.strip().partition(' ')
        out[name] = columns.split()
    return out


@pytest.mark.parametrize(
    ('doc_name', 'server_columns'),
    [
        ('CAMPAIGNS.tsv', 'CAMPAIGN_COLUMNS'),
        ('TARGETS.tsv', 'TASK_TARGET_COLUMNS'),
        ('SEARCH_TERMS.tsv', 'TASK_TERM_COLUMNS'),
        ('CHANGES.tsv', 'CHANGE_COLUMNS'),
        ('EXECUTION_LOG.tsv', 'EXECUTION_COLUMNS'),
    ],
)
def test_the_quick_reference_headers_match_the_server(doc_name, server_columns):
    """Every header line in the doc names exactly the columns the
    server reads — same names, same order, nothing extra or missing."""
    headers = _quickref_headers()
    assert doc_name in headers, sorted(headers)
    assert headers[doc_name] == list(getattr(ad_tables, server_columns))


def test_the_quick_reference_covers_exactly_the_five_tables():
    assert sorted(_quickref_headers()) == sorted([
        'CAMPAIGNS.tsv',
        'TARGETS.tsv',
        'SEARCH_TERMS.tsv',
        'CHANGES.tsv',
        'EXECUTION_LOG.tsv',
    ])
