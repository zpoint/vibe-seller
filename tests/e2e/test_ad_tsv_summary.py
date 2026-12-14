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

The repair scenarios (a broken table, a broken script + the nightly
tidy) are ``test_ad_tsv_summary_local.py`` — local-only, too slow for
the CI budget.

Assertions read the task dir's structured outputs (SUMMARY.txt's
provenance lines, CHANGES.tsv rows, notes.md) — never prose.
"""

import pytest

from app.ai.stop_gates.ad_tables import CHANGE_COLUMNS
from tests.e2e.ad_tsv_helpers import (
    amazon_store,
    finish_task,
    own_summary_stack,  # noqa: F401 — the owned server the chain builds on
    paged_console,  # noqa: F401 — the fixture, requested by name
    rows,
    say,
    store_notes,
    summary_api_client,  # noqa: F401 — the fixture chain owns the server
    summary_task_dir,
    summary_text,
)

pytestmark = [pytest.mark.e2e]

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


# Measured on MiniMax (local side server, browser cold start included).
@pytest.mark.long_budget(179)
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
    # The report tells the person: the assumption and where to set it.
    report = next(
        p
        for p in summary_task_dir(task_id).glob('AD_AUDIT_*.md')
        if p.is_file()
    )
    report_text = report.read_text(encoding='utf-8')
    assert '25' in report_text and 'notes' in report_text, report_text
    assert paged_console.writes == []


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


# Two turns on MiniMax (audit + the follow-up); 340 s measured.
@pytest.mark.long_budget(340)
def test_a_margin_follow_up_lands_in_notes_and_recomputes(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum3')
    task_id = _audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        paged_console,  # noqa: F401 — the fixture, requested by name
        store,
        f'Our ad paged_console is at {paged_console.base}. '
        + AUDIT_ASK.format(facts=''),
    )
    say(
        summary_api_client,  # noqa: F811 — the fixture
        task_id,
        # The follow-up asks for the standard summary in the user's own
        # words — what the assertions below read. "Tell me what that
        # changes" is answerable in prose (the run that failed had every
        # number right in prose and no refreshed summary), so the ask
        # and the assertion were misaligned — the fix is the question,
        # not a loosened assertion.
        'Make 35% our margin from now on — and refresh the '
        'standard summary with what that changes.',
    )
    finish_task(summary_api_client, task_id)
    # The standing standard landed in the store's notes...
    notes = store_notes(store).read_text(encoding='utf-8')
    assert 'margin: 35' in notes, notes
    # ...and the numbers were recomputed from it.
    text = summary_text(task_id)
    assert 'margin = 35' in text and '[notes line' in text, text
    assert 'break-even ACOS = margin = 35%' in text
