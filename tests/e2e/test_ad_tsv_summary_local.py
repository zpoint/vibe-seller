"""E2E (local-only): the summary repairs bad inputs and bad scripts.

The repair half of the summary contract — too slow for the CI budget,
so CI's e2e step ignores this file (see ci.yml); run it locally:

    pytest tests/e2e/test_ad_tsv_summary_local.py --e2e

4. a broken seeded table → the summary fails loudly, the agent repairs
   the input, and the run completes with no invented figures
   (MiniMax 422 s);
5. a broken summary script (the fixture plants a bug in the skill
   copy) → the agent fixes it for the run and records the correction
   where this install records corrections; the nightly tidy keeps it
   (MiniMax: audit 231 s + the catalog-sync fanout, ~16 min).

Assertions read the task dir's structured outputs (SUMMARY.txt,
CHANGES.tsv, notes.md, the correction file) — never prose.

**This module owns its server**: scenario 5 plants a bug in the shared
skill tree of the server's home and then triggers the global catalog
sync — both are server-global, so neither may touch a server anyone
else uses.
"""

import json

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
    summary_api_client,  # noqa: F401 — the fixture chain owns the server
    summary_task_dir,
    summary_text,
)
from tests.e2e.e2e_helpers import create_task, poll_task_status
from tests.e2e.test_catalog_sync import trigger_catalog_sync

pytestmark = [pytest.mark.e2e]

SELLER_FACTS = (
    'For context: we make about 40% margin, and the goal is profitable growth.'
)


def test_a_broken_table_is_repaired_not_invented(  # noqa: F811
    summary_api_client,  # noqa: F811 — the fixture
    paged_console,  # noqa: F811 — the fixture
):
    store = amazon_store(summary_api_client, 'e2e-adsum4')
    task = create_task(
        summary_api_client,  # noqa: F811 — the fixture
        "Check last week's audit numbers",
        store_id=store['id'],
        description=(
            f"Our ad paged_console is at {paged_console.base}. Last week's audit left "
            'its files in this task. Check the numbers still hold and tell '
            'me what you would change this week — do not change anything '
            'yet.'
        ),
        defer_start=True,
    )
    tid = task['id']
    seed_previous_audit_files(summary_task_dir(tid))
    # The seeded prior audit lost a column — the summary must refuse it
    # by name, and the agent repairs the input instead of guessing.
    targets = summary_task_dir(tid) / 'TARGETS.tsv'
    targets.write_text(
        targets.read_text(encoding='utf-8').replace('\tacos\troas', '\tacso'),
        encoding='utf-8',
    )
    from tests.e2e import e2e_helpers

    r = summary_api_client.post(f'{e2e_helpers.BASE_URL}/api/tasks/{tid}/start')
    r.raise_for_status()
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
    # the paged_console pages carry no ACOS column to cross-check against).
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
        task_id = _audit(summary_api_client, paged_console, store)
        # The audit completed and its arithmetic is right where it
        # matters: the saved summary prints ACOS as a percentage.
        text = summary_text(task_id)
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

        # The nightly tidy keeps the correction where the knowledge
        # design puts it, and records where its target now stands. The
        # planted bug STAYS through the tidy: in the real flow the
        # shipped tree still carries it (the agent fixed only its task
        # copy), so the correction describes a fact that still holds —
        # restoring the good script first would make the correction
        # describe a bug that no longer exists, and the tidy rightly
        # drops it as obsolete.
        relevant, _others = trigger_catalog_sync(
            summary_api_client,
            {store['id']},
            ad_tsv_helpers.OWNED_BASE_URL,
        )
        for t in relevant:
            done = poll_task_status(
                summary_api_client,  # noqa: F811 — the fixture
                t['id'],
                {'completed', 'failed'},
                fail_statuses=set(),
                timeout=900,
            )
            assert done['status'] == 'completed', done.get('error')
        assert correction.is_file(), 'the tidy dropped the correction file'
        seen = json.loads(
            (
                ad_tsv_helpers.OWNED_HOME / 'data' / 'correction-targets.json'
            ).read_text(encoding='utf-8')
        )
        assert 'knowledge/skills/amazon-ads.md' in seen, sorted(seen)
    finally:
        script.write_text(good, encoding='utf-8')


def _audit(summary_api_client, paged_console, store: dict) -> str:  # noqa: F811
    from tests.e2e.ad_tsv_helpers import create_audit_task

    task_id = create_audit_task(
        summary_api_client,  # noqa: F811 — the fixture
        'Audit our ad campaigns and tell me what to change',
        f'Our ad paged_console is at {paged_console.base}. Audit our ad campaigns '
        'and tell me what to change. Look at every campaign and its '
        'keywords and tell me which bids you would change. Do not '
        f'change anything yet. {SELLER_FACTS}',
        store['id'],
    )
    finish_task(summary_api_client, task_id)
    return task_id
