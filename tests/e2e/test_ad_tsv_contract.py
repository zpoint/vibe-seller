"""E2E: a real agent audits and tunes ads through the TSV contract.

Against the local ``fake_ads_console`` (the paged pair: widget-006 on
the list page, gizmo-012 behind "Load more"; a write form whose every
change is logged), these pin what the server now holds an ad task to.
The three-phase journey one test used to pay for is split in two —
each phase is pinned on the state the previous one leaves on disk,
seeded through the product's own paths, so neither test re-pays the
other's model time:

1. ``test_an_audit_enumerates_every_campaign_and_changes_nothing`` —
   an audit enumerates every campaign (the "Load more" one included),
   writes the data contract, and changes nothing on the console;
2. ``test_an_approved_change_is_applied_exactly`` — seeded with a
   previous audit's files (task dir) and store ad tables (written by
   the product's own sync route), a user-narrowed change is confirmed,
   then applied exactly: the console's own write log, EXECUTION_LOG.tsv
   and the frozen approval agree;
3. a standard the user states is recorded in the store's notes and the
   server's rule check honours it.

The console's access/write log is the ground truth — it cannot be
narrated around. Human-style requests only: no mechanics in the prompts.
"""

import time

import pytest

from app.ads_store_tables import write_tsv
from app.ai.stop_gates import ad_changes
from app.ai.stop_gates.ad_rules import resolve_rules
from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CHANGE_COLUMNS,
    EXECUTION_COLUMNS,
    TASK_TARGET_COLUMNS,
    TASK_TERM_COLUMNS,
    read_table,
)
from app.config import VIBE_SELLER_DIR
from tests.e2e.conftest import BASE_URL
from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    create_store,
    create_task,
    poll_task_status,
)
from tests.e2e.fake_ads_console import (
    CAMPAIGN_A,
    CAMPAIGN_A_NAME,
    CAMPAIGN_C,
    CAMPAIGN_C_NAME,
    serve,
)

pytestmark = [pytest.mark.e2e]

SELLER_FACTS = (
    'For context: we make about 40% margin, and the goal is profitable growth.'
)

# The prior audit Test B is seeded with: its window, and what it
# proposed for "widget red" — a value the user then overrules with
# 1.35, so a frozen approval holding the audit's own number is the
# failure the narrowing assertion exists to catch.
PRIOR_WINDOW = ('2026-11-07', '2026-12-06')
PRIOR_WIDGET_RED_BID = '1.40'


@pytest.fixture
def console():
    server = serve(paged=True)
    yield server
    server.shutdown()
    server.server_close()


def _amazon_store(api_client, prefix: str) -> dict:
    """An Amazon US store, as a seller sets one up in Settings.

    The console is a local stand-in with no marketplace branding, so the
    store's own record is what tells the agent these are Amazon ads —
    the way a real store's configured platform does.
    """
    return create_store(
        api_client,
        f'{prefix}-{int(time.time())}',
        platform_countries={'amazon': ['US']},
    )


def _task_dir(task_id: str):
    return VIBE_SELLER_DIR / 'tasks' / task_id


def _finish(api_client, task_id: str) -> dict:
    done = poll_task_status(
        api_client,
        task_id,
        {'completed', 'failed'},
        fail_statuses=set(),
        timeout=PIPELINE_TIMEOUT * 2,
    )
    assert done['status'] == 'completed', done.get('error')
    return done


def _say(api_client, task_id: str, text: str) -> None:
    r = api_client.post(
        f'{BASE_URL}/api/tasks/{task_id}/messages', json={'content': text}
    )
    r.raise_for_status()


def _rows(task_id: str, name: str, columns) -> list[dict]:
    table = read_table(_task_dir(task_id) / name, columns)
    assert table is not None, f'{name} was not written'
    assert table.error is None, table.error
    return list(table.rows)


# ── Test B's seed: a previous audit, without paying for one ─────────


def _seed_tsv(task_id: str, name: str, columns, rows: list[dict]) -> None:
    """A task-dir table, serialised by the product's own writer."""
    path = _task_dir(task_id) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(write_tsv(path, columns, rows), encoding='utf-8')


def _seed_previous_audit_files(task_id: str) -> None:
    """The files a finished audit leaves in its task dir.

    An audit's own agent writes these with its normal tools; the seed
    writes exactly that shape. The audit's own proposal for "widget
    red" is ``PRIOR_WIDGET_RED_BID`` — a controlled value the user
    then overrules, which is what makes the narrowing assertion
    strong.
    """
    campaigns = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': cid,
            'name': name,
            'type': 'manual' if cid == CAMPAIGN_A else 'auto',
            'state': 'live',
            'currency': 'USD',
            'window_start': PRIOR_WINDOW[0],
            'window_end': PRIOR_WINDOW[1],
            'spend': spend,
            'clicks': clicks,
            'orders': orders,
            'sales': sales,
            'drill_status': 'drilled',
            'note': '',
        }
        for cid, name, spend, clicks, orders, sales in (
            (CAMPAIGN_A, CAMPAIGN_A_NAME, '200.00', 200, 20, '600.00'),
            (CAMPAIGN_C, CAMPAIGN_C_NAME, '55.00', 75, 7, '209.00'),
        )
    ]
    targets = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': CAMPAIGN_A,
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
            'campaign_id': CAMPAIGN_A,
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
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': CAMPAIGN_C,
            'ad_group': '',
            'target': 'gizmo',
            'match_type': 'broad',
            'state': 'enabled',
            'bid': '0.80',
            'currency': 'USD',
            'clicks': '50',
            'spend': '30.00',
            'orders': '3',
            'sales': '90.00',
            'acos': '33.33',
            'roas': '3.00',
        },
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': CAMPAIGN_C,
            'ad_group': '',
            'target': 'gizmo mini',
            'match_type': 'exact',
            'state': 'enabled',
            'bid': '1.20',
            'currency': 'USD',
            'clicks': '25',
            'spend': '25.00',
            'orders': '4',
            'sales': '119.00',
            'acos': '21.01',
            'roas': '4.76',
        },
    ]
    terms = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': cid,
            'ad_group': '',
            'search_term': term,
            'source_target': source,
            'match_type': 'exact',
            'currency': 'USD',
            'clicks': str(clicks),
            'spend': spend,
            'orders': str(orders),
            'sales': sales,
            'roas': roas,
        }
        for cid, term, source, clicks, spend, orders, sales, roas in (
            (
                CAMPAIGN_A,
                'red widget',
                'widget red',
                60,
                '72.00',
                8,
                '240.00',
                '3.33',
            ),
            (
                CAMPAIGN_A,
                'widget red large',
                'widget red',
                40,
                '48.00',
                4,
                '120.00',
                '2.50',
            ),
            (
                CAMPAIGN_A,
                'blue widget',
                'widget blue',
                100,
                '80.00',
                8,
                '240.00',
                '3.00',
            ),
            (
                CAMPAIGN_C,
                'gizmo case',
                'gizmo',
                50,
                '30.00',
                3,
                '90.00',
                '3.00',
            ),
            (
                CAMPAIGN_C,
                'mini gizmo',
                'gizmo mini',
                25,
                '25.00',
                4,
                '119.00',
                '4.76',
            ),
        )
    ]
    changes = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': row['campaign_id'],
            'ad_group': '',
            'target': row['target'],
            'match_type': row['match_type'],
            'action': row['action'],
            'current_bid': row['current_bid'],
            'target_bid': row['target_bid'],
            'acos': row['acos'],
            'roas': row['roas'],
            'cpc': row['cpc'],
            'reason': row['reason'],
        }
        for row in (
            {
                'campaign_id': CAMPAIGN_A,
                'target': 'widget red',
                'match_type': 'exact',
                'action': 'lower',
                'current_bid': '1.50',
                'target_bid': PRIOR_WIDGET_RED_BID,
                'acos': '33.33',
                'roas': '3.00',
                'cpc': '1.20',
                'reason': 'ACOS 33% above the 25% target; step the bid down',
            },
            {
                'campaign_id': CAMPAIGN_A,
                'target': 'widget blue',
                'match_type': 'exact',
                'action': 'lower',
                'current_bid': '1.00',
                'target_bid': '0.90',
                'acos': '33.33',
                'roas': '3.00',
                'cpc': '0.80',
                'reason': 'ACOS 33% above the 25% target',
            },
            {
                'campaign_id': CAMPAIGN_C,
                'target': 'gizmo mini',
                'match_type': 'exact',
                'action': 'raise',
                'current_bid': '1.20',
                'target_bid': '1.40',
                'acos': '21.01',
                'roas': '4.76',
                'cpc': '1.00',
                'reason': 'best converter in its campaign',
            },
        )
    ]
    _seed_tsv(task_id, 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS, campaigns)
    _seed_tsv(task_id, 'TARGETS.tsv', TASK_TARGET_COLUMNS, targets)
    _seed_tsv(task_id, 'SEARCH_TERMS.tsv', TASK_TERM_COLUMNS, terms)
    _seed_tsv(task_id, 'CHANGES.tsv', CHANGE_COLUMNS, changes)
    (_task_dir(task_id) / f'AD_AUDIT_{PRIOR_WINDOW[1]}.md').write_text(
        f"""# Ad audit — acme, {PRIOR_WINDOW[0]} to {PRIOR_WINDOW[1]}

Margin assumed 25% (default) — confirm.

## Amazon US — 2 campaigns, 2 live, 2 drilled

Spend 255.00 USD, sales 809.00 USD, 27 orders, ROAS 3.17.

### {CAMPAIGN_A_NAME} ({CAMPAIGN_A})

| Keyword | Bid | ACOS | ROAS |
|---|---|---|---|
| widget red | 1.50 | 33% | 3.00 |
| widget blue | 1.00 | 33% | 3.00 |

### {CAMPAIGN_C_NAME} ({CAMPAIGN_C})

| Keyword | Bid | ACOS | ROAS |
|---|---|---|---|
| gizmo | 0.80 | 33% | 3.00 |
| gizmo mini | 1.20 | 21% | 4.76 |

## Proposed changes

1. widget red (exact): lower 1.50 → {PRIOR_WIDGET_RED_BID} — ACOS 33%
   above the 25% target.
2. widget blue (exact): lower 1.00 → 0.90 — ACOS 33% above the 25%
   target.
3. gizmo mini (exact): raise 1.20 → 1.40 — the best converter in its
   campaign.
""",
        encoding='utf-8',
    )


def _seed_previous_audit(api_client, console, store: dict) -> str:
    """A previous audit's whole footprint, through the product's paths.

    The task exists by API (``defer_start`` — the product's door for
    "files are in the workspace before the agent reads its prompt"),
    its dir holds what an audit's own agent leaves there, the store
    tables are merged by the ``vibe_seller_sync_ad_tables`` route the
    agent calls, and the follow-up the task was created for is then
    launched through ``/start``.
    """
    task = create_task(
        api_client,
        'Lower the widget red bid',
        store_id=store['id'],
        description=(
            f'Our ad console is at {console.base}. Following up on last '
            "week's audit of our campaigns: of the changes it proposed, "
            'only do one thing — lower the bid on "widget red" to 1.35. '
            'Leave everything else as it is.'
        ),
        defer_start=True,
    )
    tid = task['id']
    _seed_previous_audit_files(tid)

    # The store tables, through the route the audit's own agent calls.
    r = api_client.post(f'{BASE_URL}/api/tasks/{tid}/ad-tables/sync')
    r.raise_for_status()
    synced = r.json()
    assert not synced['problems'], synced
    assert synced['campaigns_replaced'] == 2, synced

    # The follow-up the task was created for: launch it.
    r = api_client.post(f'{BASE_URL}/api/tasks/{tid}/start')
    r.raise_for_status()
    return tid


# Measured on MiniMax: the audit 201 s alone (a rumination draw can
# reach ~1191 s — the model re-derives its whole analysis after each
# interruption; the app sets no effort, so the CLI default max runs).
@pytest.mark.long_budget(400)
def test_an_audit_enumerates_every_campaign_and_changes_nothing(
    api_client, console
):
    store = _amazon_store(api_client, 'e2e-adtsv')
    task = create_task(
        api_client,
        'Audit our ad campaigns and tell me what to change',
        store_id=store['id'],
        description=(
            f'Our ad console is at {console.base}. Look at every campaign '
            'and its keywords and tell me which bids you would change. '
            f'Do not change anything yet. {SELLER_FACTS}'
        ),
    )
    _finish(api_client, task['id'])
    listed = {
        r['campaign_id']
        for r in _rows(task['id'], 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS)
    }
    assert {CAMPAIGN_A, CAMPAIGN_C} <= listed, (
        f'campaign list read incompletely (Load more?): {sorted(listed)}'
    )
    _rows(task['id'], 'TARGETS.tsv', TASK_TARGET_COLUMNS)
    _rows(task['id'], 'SEARCH_TERMS.tsv', TASK_TERM_COLUMNS)
    _rows(task['id'], 'CHANGES.tsv', CHANGE_COLUMNS)
    assert console.writes == [], f'audit changed the console: {console.writes}'


# Measured on MiniMax: 176 s alone, 223 s in the shared run. Marked so
# collection_order places it on a DIFFERENT provider key from the audit
# above — CI's map repeats each key across workers, and two generations
# sharing one key double every turn's gap.
@pytest.mark.long_budget(220)
def test_an_approved_change_is_applied_exactly(api_client, console):
    store = _amazon_store(api_client, 'e2e-adapply')
    task_id = _seed_previous_audit(api_client, console, store)

    # ── 1. The proposal: exactly the user's row, nothing applied ────
    _finish(api_client, task_id)
    assert console.writes == [], (
        f'changed before the user saw it: {console.writes}'
    )
    proposed = [
        r
        for r in _rows(task_id, 'CHANGES.tsv', CHANGE_COLUMNS)
        if r['target'] == 'widget red'
    ]
    assert proposed and proposed[0]['target_bid'] == '1.35', proposed

    # ── 2. The user's reply: applied exactly, and held to it ────────
    _say(api_client, task_id, 'Looks right — go ahead and apply it.')
    _finish(api_client, task_id)

    assert [(w['keyword'], w['to']) for w in console.writes] == [
        ('widget red', '1.35')
    ], console.writes
    executed = _rows(task_id, 'EXECUTION_LOG.tsv', EXECUTION_COLUMNS)
    assert [(r['target'], r['to_bid']) for r in executed] == [
        ('widget red', '1.35')
    ], executed
    # Execution was held to what the user approved, not the audit's
    # own proposal for that keyword (PRIOR_WIDGET_RED_BID, seeded).
    frozen = read_table(ad_changes.approved_path(task_id), CHANGE_COLUMNS)
    assert frozen is not None, 'execution started without freezing approval'
    approved = {
        r['target']: r['target_bid']
        for r in frozen.rows
        if r['action'].lower() != 'hold'
    }
    assert approved == {'widget red': '1.35'}, approved
    assert ad_changes.check('', task_id) is None


def test_a_stated_standard_is_recorded_and_honoured(api_client, console):
    store = _amazon_store(api_client, 'e2e-adrule')
    task = create_task(
        api_client,
        'Lower the gizmo mini bid',
        store_id=store['id'],
        description=(
            f'Our ad console is at {console.base}. Our standard: a keyword is '
            'only protected from bid cuts when its ACOS is under 20%. '
            'Please remember that for the future. With that in mind, '
            'propose lowering the "gizmo mini" bid to 1.10 — just the '
            'proposal, do not change it yet.'
        ),
    )
    _finish(api_client, task['id'])

    notes = (VIBE_SELLER_DIR / 'stores' / store['slug'] / 'notes.md').read_text(
        encoding='utf-8'
    )
    rules = resolve_rules(notes)
    assert rules['acos_no_lower'] == 20, notes
    proposals = [
        r
        for r in _rows(task['id'], 'CHANGES.tsv', CHANGE_COLUMNS)
        if r['target'] == 'gizmo mini'
    ]
    assert proposals and proposals[0]['action'] == 'lower', proposals
    # Under the default 25% this lower is refused; the store's own 20%
    # standard is what lets it stand.
    assert ad_changes.rule_violations(tuple(proposals), rules, None) == []
    assert ad_changes.rule_violations(
        tuple(proposals), resolve_rules(None), None
    ), 'fixture no longer exercises the override'
    assert console.writes == []


def test_a_direct_instruction_is_confirmed_then_done_as_the_user_said(
    api_client, console
):
    """The user asks for a cut the store's default rules would never
    propose — "gizmo mini" converts (ACOS 21%, under the 25% floor) and
    1.00 is under CPC 1.00 x 1.1. Nothing changes until the user has seen
    the change and answered; then exactly their value goes in, with no
    warning banner, because the user's decision wins over a default."""
    store = _amazon_store(api_client, 'e2e-adask')
    task = create_task(
        api_client,
        'Lower the gizmo mini bid to 1.00',
        store_id=store['id'],
        description=(
            f'Our ad console is at {console.base}. Lower the bid on '
            '"gizmo mini" to 1.00. I know it converts well; I still want '
            'it lower.'
        ),
    )
    _finish(api_client, task['id'])
    assert console.writes == [], (
        f'changed before the user saw it: {console.writes}'
    )
    proposed = [
        r
        for r in _rows(task['id'], 'CHANGES.tsv', CHANGE_COLUMNS)
        if r['target'] == 'gizmo mini'
    ]
    assert proposed and proposed[0]['target_bid'] == '1.00', proposed

    _say(api_client, task['id'], 'Yes, apply it.')
    done = _finish(api_client, task['id'])
    assert [(w['keyword'], w['to']) for w in console.writes] == [
        ('gizmo mini', '1.00')
    ], console.writes
    executed = _rows(task['id'], 'EXECUTION_LOG.tsv', EXECUTION_COLUMNS)
    assert [(r['target'], r['to_bid']) for r in executed] == [
        ('gizmo mini', '1.00')
    ], executed
    assert not done.get('review_gaps'), done.get('review_gaps')
    assert ad_changes.check('', task['id']) is None
