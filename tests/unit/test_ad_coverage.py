"""ad_coverage: an audit covered what it declared, with consistent numbers.

Each case is one incident the old prose gates were built for, now
checked against the TSV contract. Figures are round and invented.
"""

from datetime import date
import uuid

import pytest

from app.ai.stop_gates import ad_coverage
from tests.unit.ad_fixtures import AdTask

pytestmark = pytest.mark.unit

TODAY = date.today().isoformat()


@pytest.fixture
def task(monkeypatch):
    t = AdTask(f'cov-{uuid.uuid4().hex[:8]}', monkeypatch)
    t.declare('audit')
    t.targets([('amazon', 'SA')])
    return t


def campaign(cid='A1234567', **kw):
    row = {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': cid,
        'name': f'Widget {cid[-2:]}',
        'type': 'SP',
        'state': 'enabled',
        'currency': 'SAR',
        'window_start': '2026-01-01',
        'window_end': TODAY,
        'spend': '100',
        'clicks': '50',
        'orders': '5',
        'sales': '400',
        'drill_status': 'drilled',
        'note': '',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def full_drill(task, cid='A1234567', term_spend=(60, 40), **kw):
    task.drill(
        cid,
        [
            {
                'ad_group': 'g1',
                'target': 'widget',
                'match_type': 'exact',
                'spend': '60',
                'clicks': '30',
            },
            {
                'ad_group': 'g1',
                'target': 'gadget',
                'match_type': 'phrase',
                'spend': '40',
                'clicks': '20',
            },
        ],
        [
            {'ad_group': 'g1', 'search_term': f'term {i}', 'spend': str(s)}
            for i, s in enumerate(term_spend)
        ],
        **kw,
    )


def findings(task):
    deny = ad_coverage.check('', task.id)
    if deny is None:
        return [], []
    return list(deny.gaps), list(deny.contradictions)


def test_complete_audit_passes(task):
    task.campaigns([campaign()])
    full_drill(task)
    assert findings(task) == ([], [])


def test_non_audit_kinds_owe_no_coverage(task):
    task.declare('investigate')
    task.campaigns([campaign(drill_status='drilled')])  # nothing drilled
    assert ad_coverage.check('', task.id) is None


def test_a_user_named_change_owes_no_coverage(task):
    """ "Lower widget-006 to 1.00" is not a coverage question.

    Declared `audit` this workspace is refused for an undrilled market:
    the user named one row, and the kind that owes the whole list made
    the agent go and read it (CI PR #232, 108k tokens, then a timeout).
    """
    scope = {
        'combos': [{'platform': 'amazon', 'country': 'SA'}],
        'campaigns': ['A1234567'],
    }
    task.declare('change', scope)
    task.campaigns([campaign(drill_status='drilled')])  # nothing drilled
    assert ad_coverage.check('', task.id) is None
    # The kind needs no enumeration file at all — just its own rows.
    (task.dir / 'CAMPAIGNS.tsv').unlink()
    task.changes([
        {
            'platform': 'amazon',
            'country': 'SA',
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'action': 'lower',
            'current_bid': '1.20',
            'target_bid': '1.00',
            'acos': '',
            'roas': '',
            'cpc': '',
            'reason': 'the user asked for it',
        }
    ])
    assert ad_coverage.check('', task.id) is None
    # Control: the same workspace declared as the agent's own judgement.
    task.declare('audit', scope)
    assert ad_coverage.check('', task.id) is not None


def test_undeclared_data_asks_for_a_declaration(task):
    """The agent is told to declare; the seller's caveat says only what
    was not checked — the instruction is not for the seller."""
    (task.dir / 'AD_TASK.json').unlink()
    task.campaigns([campaign()])
    deny = ad_coverage.check('', task.id)
    assert deny is not None
    assert 'declare_ad_task' in deny.reason
    assert deny.gaps == (
        'The agent did not declare what kind of ad task this was, so '
        'its coverage was not checked.',
    )
    assert 'declare_ad_task' not in deny.gaps[0]


def test_undeclared_and_no_data_is_not_an_ad_task(task):
    (task.dir / 'AD_TASK.json').unlink()
    assert ad_coverage.check('', task.id) is None


def test_missing_campaigns_file(task):
    gaps, _ = findings(task)
    assert any('CAMPAIGNS.tsv missing' in g for g in gaps)


def test_owed_marketplace_absent(task):
    """A 5-market store once got a 1-market audit."""
    task.targets([('amazon', 'SA'), ('amazon', 'AE'), ('noon', 'SA')])
    task.campaigns([campaign()])
    full_drill(task)
    gaps, _ = findings(task)
    assert sum('owed by the declaration' in g for g in gaps) == 2


def test_a_narrow_declaration_owes_only_its_combo(task):
    task.targets([('amazon', 'SA'), ('amazon', 'AE')])
    task.declare('audit', {'combos': [{'platform': 'amazon', 'country': 'SA'}]})
    task.campaigns([campaign()])
    full_drill(task)
    assert findings(task) == ([], [])


def test_outside_declared_scope(task):
    task.declare('audit', {'combos': [{'platform': 'amazon', 'country': 'SA'}]})
    task.campaigns([campaign(), campaign('A7654321', country='AE')])
    full_drill(task)
    gaps, _ = findings(task)
    assert any('outside the declared scope' in g for g in gaps)


def test_an_empty_marketplace_is_one_noted_row(task):
    task.campaigns([campaign(cid='', note='no campaigns in this market')])
    assert findings(task) == ([], [])


def test_live_campaign_not_drilled(task):
    task.campaigns([campaign(drill_status='inactive')])
    gaps, _ = findings(task)
    assert any('live campaign marked inactive' in g for g in gaps)


def test_blocked_needs_a_reason(task):
    task.campaigns([campaign(drill_status='blocked')])
    assert any('blocked without a note' in g for g in findings(task)[0])
    task.campaigns([campaign(drill_status='blocked', note='console error')])
    assert findings(task) == ([], [])


def test_drilled_without_files(task):
    """12 campaigns claimed drilled, 4 rows in the run's tables."""
    task.campaigns([campaign()])
    gaps, _ = findings(task)
    assert any(
        'marked drilled but no rows for it in TARGETS.tsv' in g for g in gaps
    )


def test_a_zero_spend_campaign_owes_no_search_terms(task):
    """A live campaign with nothing spent in the window legitimately
    has targets but no search terms; a campaign that spent and has no
    term rows is a gap."""
    task.campaigns([campaign(spend='0')])
    task.drill(
        'A1234567',
        [
            {
                'ad_group': 'g1',
                'target': 'widget',
                'match_type': 'exact',
                'spend': '0',
            }
        ],
        [],
    )
    assert findings(task) == ([], [])
    task.campaigns([campaign()])
    task.drill(
        'A1234567',
        [
            {
                'ad_group': 'g1',
                'target': 'widget',
                'match_type': 'exact',
                'spend': '60',
            }
        ],
        [],
    )
    gaps, _ = findings(task)
    assert any('no rows for it in SEARCH_TERMS.tsv' in g for g in gaps), gaps


def test_partial_search_term_capture(task):
    """noon's top-15 tab read instead of the export: 0.27 of the total."""
    task.campaigns([campaign()])
    full_drill(task, term_spend=(20, 7))
    assert any('search terms cover 27%' in g for g in findings(task)[0])


def test_search_terms_above_targeting_is_a_contradiction(task):
    """Ratios of 1.26 and 13.3 came from joining the wrong campaign."""
    task.campaigns([campaign()])
    full_drill(task, term_spend=(100, 30))
    _, contradictions = findings(task)
    assert any('exceeds targeting' in c for c in contradictions)


def test_campaign_row_disagreeing_with_its_layer(task):
    task.campaigns([campaign(spend='300')])
    full_drill(task)
    _, contradictions = findings(task)
    assert any('joined to the wrong id' in c for c in contradictions)


def test_campaign_narrowed_scope_checks_only_those(task):
    task.declare(
        'audit',
        {
            'combos': [{'platform': 'amazon', 'country': 'SA'}],
            'campaigns': ['A1234567'],
        },
    )
    task.campaigns([campaign(), campaign('A7654321', drill_status='inactive')])
    full_drill(task)
    assert findings(task) == ([], [])


def test_store_rows_are_not_this_runs_coverage(task):
    """A campaign a PREVIOUS run synced — rows sit in the store tables —
    but this run marks drilled with no rows of its own, is a gap:
    coverage is about this run, never stale store data."""
    task.store_targets([
        {
            'platform': 'amazon',
            'country': 'SA',
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'spend': '60',
        }
    ])
    task.store_terms([
        {
            'platform': 'amazon',
            'country': 'SA',
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'search_term': 'term 1',
            'spend': '60',
        }
    ])
    task.campaigns([campaign()])
    gaps, _ = findings(task)
    assert any('no rows for it in TARGETS.tsv' in g for g in gaps), gaps


def test_missing_declaration_names_the_loaded_tool():
    """Observed live: an agent searched ToolSearch (deferred tools only),
    found nothing, and shipped an undeclared audit believing the tool was
    unavailable. The refusal names the exact, already-loaded tool."""
    msg = ad_coverage.MISSING_DECLARATION
    assert 'mcp__vibe-seller__vibe_seller_declare_ad_task' in msg
    assert 'already in your tool list' in msg
    assert 'cannot be back-filled' not in msg


def test_a_named_campaign_scope_is_not_a_shrinking_market(task):
    """Naming two campaigns is not under-reading the marketplace.

    The shrink check compares a combo's listed campaigns with the
    store's recent history (6 TSVs here) and caught real lazy lists —
    but a phase that DECLARED a campaign subset lists only those.
    Observed live: "just the widget-006 family on Amazon SA" read as a
    collapse, and the agent was told to re-enumerate a market nobody
    asked about.
    """
    task.store_targets([
        {
            'platform': 'amazon',
            'country': 'SA',
            'campaign_id': f'A90000{i:02d}',
            'ad_group': 'g1',
            'target': 'x',
            'match_type': 'exact',
        }
        for i in range(6)
    ])
    task.declare(
        'audit',
        {
            'combos': [{'platform': 'amazon', 'country': 'SA'}],
            'campaigns': ['A1234567'],
        },
    )
    task.campaigns([campaign()])
    full_drill(task)
    gaps, _ = findings(task)
    assert not any('in the last weeks' in g for g in gaps), gaps


def test_a_missing_declaration_has_its_own_round(task):
    """Asking for the declaration must not spend coverage's round: after
    the agent declares, its real coverage gaps are still raised once."""
    (task.dir / 'AD_TASK.json').unlink()
    task.campaigns([campaign()])
    deny = ad_coverage.check('', task.id)
    assert deny is not None and deny.gate != ad_coverage.GATE_NAME
