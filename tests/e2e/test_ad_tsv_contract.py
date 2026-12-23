"""E2E: a real agent audits and tunes ads through the TSV contract.

Against the local ``fake_ads_console`` (the paged pair: widget-006 on
the list page, gizmo-012 behind "Load more"; a write form whose every
change is logged), these pin what the server now holds an ad task to.
The three-phase journey one test used to pay for is split in two —
each phase is pinned on the state the previous one leaves on disk,
seeded through the product's own paths, so neither test re-pays the
other's model time:

1. ``test_an_enumeration_reaches_every_campaign_and_changes_nothing`` —
   a whole-account listing pages through "Load more" and reaches every
   campaign, without touching anything. The full audit loop's own TSV
   contract (four files, coverage, arithmetic) stays paid for by the
   summary series and by this module's change/apply cases below, so
   this one buys only the judgment it exists for: the enumeration
   itself. A listing is a figures question — the skill's own kind
   table maps it to ``investigate``, which writes no TSVs — so the
   proof is the console's access log plus the answer;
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

import pytest

from app.ai.stop_gates import ad_changes
from app.ai.stop_gates.ad_rules import resolve_rules
from app.ai.stop_gates.ad_tables import (
    CHANGE_COLUMNS,
    EXECUTION_COLUMNS,
    read_table,
)
from app.config import VIBE_SELLER_DIR
from tests.e2e.conftest import BASE_URL
from tests.e2e.e2e_helpers import create_task
from tests.e2e.fake_ads_console import (
    CAMPAIGN_A,
    CAMPAIGN_C,
    serve,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]


@pytest.fixture
def console():
    server = serve(paged=True)
    yield server
    server.shutdown()
    server.server_close()


from tests.e2e.ad_tsv_helpers import (
    amazon_store as _amazon_store_seed,
    finish_task as _finish_task,
    rows as _rows_of,
    say as _say_to,
    seed_previous_audit_files,
)


def _amazon_store(api_client, prefix: str) -> dict:
    """An Amazon US store, as a seller sets one up in Settings."""
    return _amazon_store_seed(api_client, prefix)


def _task_dir(task_id: str):
    return VIBE_SELLER_DIR / 'tasks' / task_id


def _finish(api_client, task_id: str) -> dict:
    return _finish_task(api_client, task_id)


def _say(api_client, task_id: str, text: str) -> None:
    _say_to(api_client, task_id, text)


def _rows(task_id: str, name: str, columns) -> list[dict]:
    return _rows_of(_task_dir(task_id), name, columns)


# ── Test B's seed: a previous audit, without paying for one ─────────


def _seed_previous_audit_files(task_id: str) -> None:
    """The prior audit's files, written into this task's dir."""
    seed_previous_audit_files(_task_dir(task_id))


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


def test_an_enumeration_reaches_every_campaign_and_changes_nothing(
    api_client, console
):
    """A whole-account listing must page the whole list.

    The judgment this test exists for: an ad account's campaign list can
    be paged (here, one campaign on page 1, the second behind "Load
    more"), and a read that stops at page 1 silently reports half the
    account — the failure noon's lazy list produced live. No gate can
    catch it: a campaign absent from the enumerated table is invisible
    to every check downstream. So the ask is a plain listing (a figures
    question — the skill maps it to ``investigate``, read and propose
    nothing), and the proof is two facts only a paged read can produce:
    the second page of the list was actually fetched, and the answer
    names the campaign that exists nowhere else. The audit loop's own
    TSV contract is not re-paid here; the summary series and the
    change/apply cases below carry it.
    """
    store = _amazon_store(api_client, 'e2e-adtsv')
    task = create_task(
        api_client,
        'List our ad campaigns',
        store_id=store['id'],
        description=(
            f'Our ad console is at {console.base}. I want the full list '
            'of our campaigns — every one, with its name and ID. Just '
            'the list, nothing else.'
        ),
    )
    done = _finish(api_client, task['id'])
    # The act, ground truth off the console: the second page of the
    # campaign list was fetched (the "Load more" click).
    served = console.served()
    assert '/campaigns?page=2' in served, (
        f'the campaign list was read without paging — the campaign '
        f'behind "Load more" was never seen: {served}'
    )
    # The deliverable: the answer names every campaign (name or ID).
    # gizmo-012 exists nowhere but the second page, so naming it is
    # positive evidence only a paged read can produce.
    result = (done.get('result') or '').lower()
    assert 'gizmo-012' in result or CAMPAIGN_C in result, (
        f'the campaign behind "Load more" is missing from the answer: '
        f'{done.get("result")}'
    )
    assert 'widget-006' in result or CAMPAIGN_A in result, (
        f'the first campaign is missing from the answer: {done.get("result")}'
    )
    # Read-only: a listing changes nothing on the console.
    assert console.writes == [], (
        f'listing changed the console: {console.writes}'
    )


# Measured on MiniMax: 176 s alone, 223 s in the shared run. This
# module's one heavy generation (two turns: propose, then apply), so
# it leads a worker's queue rather than sitting behind short tests.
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
    # own proposal for that keyword (1.40, seeded).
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
