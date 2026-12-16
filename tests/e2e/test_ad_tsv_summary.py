"""E2E: the audit's arithmetic comes from the script, with provenance.

``ads_tsv.py summary`` moved the audit's arithmetic — window, totals,
per-row ratios, thresholds — out of the model's head and into code,
after a MiniMax audit spent 1191 s re-deriving them from scratch after
every small interruption. These pin the contract a user actually
experiences, on a real agent:

1. a store with no margin in its notes → the summary (saved as
   ``SUMMARY.txt``) carries the assumed 25 % and the report says so;
2. a threshold the user set in notes before the run → the numbers use
   it (the protected rows are held, not cut) and a follow-up "why" is
   answered from the recorded source;
3. "make 35 % our margin from now on" → the line lands in notes.md
   through the workspace tools and the numbers are recomputed.

Scenarios 2 and 3 are about what the STANDING STANDARD does to the
numbers, not about running an audit: each starts from the files a
finished audit leaves behind (``seed_previous_audit_files`` — the same
shape an audit's own agent writes), so the turn under test is the
follow-up itself. Only scenario 1 pays for a full audit, because its
assertion is about the audit's own summary.

The repair scenarios (a broken table, a broken script + the nightly
tidy) are ``test_ad_tsv_summary_local.py`` — local-only, too slow for
the CI budget.

Assertions read the task dir's structured outputs (SUMMARY.txt's
provenance lines, CHANGES.tsv rows, notes.md) — never prose.
"""

import pytest

from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CHANGE_COLUMNS,
    TASK_TARGET_COLUMNS,
    TASK_TERM_COLUMNS,
    read_table,
)
from tests.e2e import e2e_helpers
from tests.e2e.ad_tsv_helpers import (
    amazon_store,
    finish_task,
    own_summary_stack,  # noqa: F401 — the owned server the chain builds on
    paged_console,  # noqa: F401 — the fixture, requested by name
    rows,
    say,
    seed_previous_audit_files,
    start_deferred_task,
    store_notes,
    summary_api_client,  # noqa: F401 — the fixture chain owns the server
    summary_task_dir,
    summary_text,
)
from tests.e2e.e2e_helpers import create_task
from tests.e2e.fake_ads_console import CAMPAIGN_A, CAMPAIGN_C

pytestmark = [pytest.mark.e2e]

SELLER_FACTS = (
    'For context: we make about 40% margin, and the goal is profitable growth.'
)

AUDIT_ASK = (
    'Audit our ad campaigns and tell me what to change. Look at every '
    'campaign and its keywords and tell me which bids you would change. '
    'Do not change anything yet. {facts}'
)


def bound_summary_store(
    api_client,  # noqa: F811 — the fixture
    prefix: str,
) -> dict:
    """A store the module's fake ads service says is authorized — the
    API-bound door, synced as the product does it (the service
    authorizes stores whose name carries its mark)."""
    import time as _time

    from tests.e2e import fake_ads_service
    from tests.e2e.e2e_helpers import BASE_URL

    resp = api_client.post(
        f'{BASE_URL}/api/stores',
        json={
            'name': (
                f'{prefix}{fake_ads_service.AUTHORIZED_MARK}'
                f'{int(_time.time() * 1000) % 10_000_000_000}'
            ),
            'platforms': ['amazon'],
            'platform_countries': {'amazon': ['US']},
        },
    )
    resp.raise_for_status()
    r = api_client.post(f'{BASE_URL}/api/ads/stores/sync')
    r.raise_for_status()
    return resp.json()


def _audit_task(
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
    store: dict,
    description: str,
) -> str:
    from tests.e2e.ad_tsv_helpers import create_audit_task

    task_id = create_audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        'Audit our ad campaigns and tell me what to change',
        description,
        store['id'],
    )
    finish_task(summary_api_client, task_id)
    return task_id


def _seeded_task(api_client, store: dict, title: str, description: str) -> str:
    """A task that starts where a finished audit left its footprint.

    The seed writes exactly the shape an audit's own agent leaves
    (``seed_previous_audit_files``), the store tables are merged through
    the ``ad-tables/sync`` route the audit's own agent calls (the
    product path ``test_ad_tsv_contract._seed_previous_audit`` uses), and
    the follow-up the task was created for is launched through
    ``/start`` — so the turn under test is the follow-up on that audit,
    not the audit that produced them.
    """
    task = create_task(
        api_client,
        title,
        store_id=store['id'],
        description=description,
        defer_start=True,
    )
    tid = task['id']
    seed_previous_audit_files(summary_task_dir(tid))
    r = api_client.post(
        f'{e2e_helpers.BASE_URL}/api/tasks/{tid}/ad-tables/sync'
    )
    r.raise_for_status()
    synced = r.json()
    assert not synced['problems'], synced
    return start_deferred_task(api_client, task)


# GLM-5.3 Flash, local side server (the audit itself; e2e-speedup
# re-measure, 4-way parallel peak-hour run).
@pytest.mark.long_budget(400)
def test_a_missing_margin_is_assumed_and_said(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum1')
    task_id = _audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        paged_console,  # noqa: F401 — the fixture, requested by name
        store,
        f'Our ad paged_console is at {paged_console.base}. '
        + AUDIT_ASK.format(facts=''),
    )
    # The summary carries the assumed default, provenance and all.
    text = summary_text(task_id)
    assert 'margin = 25' in text and '[default' in text, text
    # The report tells the person: the assumption, said as a default.
    report = next(
        p
        for p in summary_task_dir(task_id).glob('AD_AUDIT_*.md')
        if p.is_file()
    )
    report_text = report.read_text(encoding='utf-8')
    assert '25' in report_text, report_text
    assert paged_console.writes == []
    # The audit enumerated every campaign the paged console holds —
    # including the one behind "Load more" — and wrote the four TSVs
    # the contract names, readable by their columns (the coverage the
    # contract module's enumerate case used to pin before it became
    # enumerate-only).
    campaign_ids = {
        r['campaign_id']
        for r in rows(
            summary_task_dir(task_id), 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS
        )
    }
    assert {CAMPAIGN_A, CAMPAIGN_C} <= campaign_ids, sorted(campaign_ids)
    for name, columns in (
        ('CAMPAIGNS.tsv', CAMPAIGN_COLUMNS),
        ('TARGETS.tsv', TASK_TARGET_COLUMNS),
        ('SEARCH_TERMS.tsv', TASK_TERM_COLUMNS),
        ('CHANGES.tsv', CHANGE_COLUMNS),
    ):
        table = read_table(summary_task_dir(task_id) / name, columns)
        assert table is not None and table.error is None, (
            name,
            table.error if table else 'missing',
        )


# Two turns on one bound store (the audit, then the "why" follow-up).
@pytest.mark.long_budget(390)
def test_a_user_set_threshold_moves_the_numbers_and_is_traceable(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
):
    """The user's preset threshold moves the audit's numbers, traceably.

    The store is BOUND to the module's fake ads service — the API is
    the one data source (no console, no seeded files: a seeded variant
    left the numbers' home ambiguous, and the agent chased a Seller
    Central sign-in for ten minutes after the API refusal). The user
    raised their ACOS protection line BEFORE the run — the notes line
    is the only place the 40 lives; the prompt never names it, so the
    numbers can only use it by reading the store's standing standard.
    """
    store = bound_summary_store(summary_api_client, 'e2e-adsum2')
    store_notes(store).write_text('acos_no_lower: 40\n', encoding='utf-8')
    task_id = _audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        None,  # noqa: F811 — no console: the API is the only door.
        store,
        AUDIT_ASK.format(facts=SELLER_FACTS),
    )
    # The numbers used it: provenance names the notes line...
    text = summary_text(task_id)
    assert 'acos_no_lower = 40' in text and '[notes line' in text, text
    # ...and the service's waste half — every keyword at 31 % ACOS —
    # is held, not cut: above the default 25 it would be lowerable,
    # under the user's 40 it must stay.
    changes = rows(summary_task_dir(task_id), 'CHANGES.tsv', CHANGE_COLUMNS)
    lowered = [r for r in changes if r['action'].lower() == 'lower']
    assert not lowered, [r['target'] for r in lowered]

    # A "why" follow-up is answered from the recorded source.
    say(summary_api_client, task_id, 'Why is the ACOS protection line 40%?')
    done = finish_task(summary_api_client, task_id)
    answer = done.get('result') or ''
    assert '40' in answer and 'notes' in answer.lower(), answer


# One turn on a seeded audit (measured 210 s with the store tables
# synced, GLM-5.3 Flash, local side server — vs a full audit at
# 383 s plus this turn before).
@pytest.mark.long_budget(240)
def test_a_margin_follow_up_lands_in_notes_and_recomputes(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum3')
    task_id = _seeded_task(
        summary_api_client,  # noqa: F811 — the fixture
        store,
        'Our margin',
        "Last week's audit left its files in this task. Make 35% our "
        'margin from now on — and refresh the standard summary.',
    )
    # The ask names the standard summary — what the assertions below
    # read. "With what that changes" (an earlier wording) made the
    # agent re-decide every row and write a fresh report the
    # assertions never looked at.
    finish_task(summary_api_client, task_id)
    # The standing standard landed in the store's notes...
    notes = store_notes(store).read_text(encoding='utf-8')
    assert 'margin: 35' in notes, notes
    # ...and the numbers were recomputed from it.
    text = summary_text(task_id)
    assert 'margin = 35' in text and '[notes line' in text, text
    assert 'break-even ACOS = margin = 35%' in text
