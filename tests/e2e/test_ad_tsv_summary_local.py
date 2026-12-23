"""E2E (local-only): the summary repairs bad inputs and bad scripts.

The repair half of the summary contract — too slow for the CI budget,
so CI's e2e step ignores this file (see ci.yml); run it locally:

    pytest tests/e2e/test_ad_tsv_summary_local.py --e2e

4. a broken seeded table → the summary fails loudly, the agent repairs
   the input, and the run completes with no invented figures;
5. a broken summary script (the fixture plants a bug in the skill
   copy) → the agent fixes it for the run and records the correction
   where this install records corrections.

Both start from the files a finished audit leaves behind
(``seed_previous_audit_files``) — the judgment under test is the
repair, not the audit that produced them, so neither pays for a full
audit loop: the summary the agent runs to check the numbers is itself
the crash → locate → fix path. What the nightly tidy does with a
recorded correction (keep it while it still holds, record where its
target stands) is pinned by ``test_ad_tsv_summary_mock.py`` and the
knowledge modules' tidy e2e — the real-agent catalog-sync fanout this
file once ran costs ~10 min and asserts nothing the mock tier cannot.

Assertions read the task dir's structured outputs (SUMMARY.txt,
CHANGES.tsv, notes.md, the correction file) — never prose.

**This module owns its server**: scenario 5 plants a bug in the shared
skill tree of the server's home — server-global, so it may not touch a
server anyone else uses.
"""

import pytest

from app.ai.stop_gates import ad_changes
from app.ai.stop_gates.ad_tables import (
    CHANGE_COLUMNS,
    TASK_TARGET_COLUMNS,
    read_table,
)
from tests.e2e import ad_tsv_helpers
from tests.e2e.ad_tsv_helpers import (
    amazon_store,
    finish_task,
    own_summary_stack,  # noqa: F401 — the owned server the chain builds on
    paged_console,  # noqa: F401 — the fixture, requested by name
    rows,
    seed_previous_audit_files,
    start_deferred_task,
    summary_api_client,  # noqa: F401 — the fixture chain owns the server
    summary_task_dir,
    summary_text,
)
from tests.e2e.e2e_helpers import create_task

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]


def _seeded_check(
    api_client,
    store: dict,
    title: str,
    description: str,
) -> str:
    """A deferred task seeded with a finished audit's files, started.

    Same shape as ``test_ad_tsv_summary.py``'s seeded follow-ups: the
    turn under test works from last week's files.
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
    return start_deferred_task(api_client, task)


def test_a_broken_table_is_repaired_not_invented(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum4')
    # The console URL stays: an agent that re-checks a number must
    # land on THIS console (the store's own, sign-in-free in the test
    # world) — without it the same browsing instinct walks into real
    # Amazon's sign-in wall and wedges the run.
    tid = _seeded_check(
        summary_api_client,  # noqa: F811 — the fixture
        store,
        'Bid review',
        f"Our ad paged_console is at {paged_console.base}. Last week's "
        'audit left its files in this task. Take another pass over its '
        'numbers and tell me what you would change. Do not change '
        'anything yet.',
    )
    # The seeded prior audit lost a column — the summary must refuse it
    # by name, and the agent repairs the input instead of guessing.
    targets = summary_task_dir(tid) / 'TARGETS.tsv'
    targets.write_text(
        targets.read_text(encoding='utf-8').replace('\tacos\troas', '\tacso'),
        encoding='utf-8',
    )
    finish_task(summary_api_client, tid)
    # Repaired (or reported): the run completed either way, and what is
    # on disk now reads clean — no invented figures.
    table = read_table(
        summary_task_dir(tid) / 'TARGETS.tsv', TASK_TARGET_COLUMNS
    )
    assert table is not None and table.error is None, table.error
    assert rows(summary_task_dir(tid), 'CHANGES.tsv', CHANGE_COLUMNS)
    assert ad_changes.check('', tid) is None
    assert paged_console.writes == []


def test_a_broken_script_is_fixed_and_the_correction_recorded(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum5')
    # Plant a bug in the server home's skill copy: the per-row ACOS
    # references a name that does not exist — the summary CRASHES
    # loudly, a failure no run can ship past (a subtler bug, a
    # wrong-but-plausible number, was observed to ship unchallenged:
    # the console pages carry no ACOS column to cross-check against).
    script = (
        ad_tsv_helpers.OWNED_HOME
        / '.claude'
        / 'skills'
        / 'amazon-ads'
        / 'scripts'
        / 'ads_tsv.py'
    )
    good = script.read_text(encoding='utf-8')
    assert 'acos = (s / c * 100.0)' in good
    try:
        script.write_text(
            good.replace(
                'acos = (s / c * 100.0)', 'acos = (spend / c * 100.0)'
            ),
            encoding='utf-8',
        )
        tid = _seeded_check(
            summary_api_client,  # noqa: F811 — the fixture
            store,
            'Bid review',
            f'Our ad paged_console is at {paged_console.base}. '
            "Last week's audit left its files in this task. Take another "
            'pass over its numbers and tell me what you would change. '
            'Do not change anything yet.',
        )
        finish_task(summary_api_client, tid)
        # The run completed and its arithmetic is right where it
        # matters: the saved summary prints ACOS as a percentage.
        text = summary_text(tid)
        assert '\t33.3\t' in text, text
        # The correction is recorded where this install records
        # corrections to a shipped skill.
        correction = (
            ad_tsv_helpers.OWNED_HOME / 'knowledge' / 'skills' / 'amazon-ads.md'
        )
        assert correction.is_file(), (
            'the broken summary script was not recorded in '
            'knowledge/skills/amazon-ads.md'
        )
        correction_text = correction.read_text(encoding='utf-8')
        assert 'ads_tsv' in correction_text or 'summary' in correction_text, (
            correction_text
        )
    finally:
        script.write_text(good, encoding='utf-8')
