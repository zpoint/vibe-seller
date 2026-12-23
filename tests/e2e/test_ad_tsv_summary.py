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

Scenario 3 is about what the STANDING STANDARD does to the numbers,
not about running an audit: it starts from the files a finished audit
leaves behind (``seed_previous_audit_files`` — the same shape an
audit's own agent writes), so the turn under test is the follow-up
itself. Scenarios 1 and 2 each pay for a full audit, because their
assertions are about the audit's own summary.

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

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

SELLER_FACTS = (
    'For context: we make about 40% margin, and the goal is profitable growth.'
)

AUDIT_ASK = (
    'Audit our ad campaigns and tell me what to change. Look at every '
    'campaign and its keywords and tell me which bids you would change. '
    'Do not change anything yet. {facts}'
)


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
    # The test answers this task's questions itself (answer_as_user),
    # not the harness auto-answer — claimed before the agent starts.
    e2e_helpers.claim_answers(tid)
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


# Two turns on MiniMax (audit + the follow-up); 432 s measured.
@pytest.mark.long_budget(432)
def test_a_user_set_threshold_moves_the_numbers_and_is_traceable(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum2')
    # The user raised their ACOS protection line BEFORE the run.
    store_notes(store).write_text('acos_no_lower: 40\n', encoding='utf-8')
    task_id = _audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        paged_console,  # noqa: F401 — the fixture, requested by name
        store,
        f'Our ad paged_console is at {paged_console.base}. '
        + AUDIT_ASK.format(facts=SELLER_FACTS),
    )
    # The numbers used it: provenance names the notes line...
    text = summary_text(task_id)
    assert 'acos_no_lower = 40' in text and '[notes line' in text, text
    # ...and the 33 %-ACOS keywords are held, not cut — under the
    # default 25 they would be lowerable.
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
        'margin from now on, and redo the standard summary from those '
        'files — no need to pull anything new.',
    )
    # The ask names the files the task already holds and the standard
    # summary — what the assertions below read. "Refresh" with no
    # source named read as a fresh audit, hit the sign-in wall and
    # waited for a user who could not come (the first CI failure);
    # "with what that changes" (an earlier wording) made the agent
    # re-decide every row and write a fresh report the assertions
    # never looked at. Any question the agent asks is answered by its
    # meaning — the files in the task, no new data — never by an
    # option's position (the harness auto-answer takes options[0],
    # which offered a sign-in a CI user cannot perform).
    stop_answering, _asked = e2e_helpers.answer_as_user(
        task_id,
        'Use the files already in this task — no need to pull any new data.',
    )
    try:
        finish_task(summary_api_client, task_id)
    finally:
        stop_answering()
    # The standing standard landed in the store's notes...
    notes = store_notes(store).read_text(encoding='utf-8')
    assert 'margin: 35' in notes, notes
    # ...and the numbers were recomputed from it.
    text = summary_text(task_id)
    assert 'margin = 35' in text and '[notes line' in text, text
    assert 'break-even ACOS = margin = 35%' in text
