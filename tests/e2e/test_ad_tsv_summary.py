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
   through the workspace tools and the numbers are recomputed;
4. a broken seeded table → the summary fails loudly, the agent repairs
   the input, and the run completes with no invented figures;
5. a broken summary script (the fixture plants a bug in the skill
   copy) → the agent fixes it for the run and records the correction
   where this install records corrections; the nightly tidy keeps it.

Assertions read the task dir's structured outputs (SUMMARY.txt's
provenance lines, CHANGES.tsv rows, notes.md) — never prose.

**This module owns its server**: scenario 5 plants a bug in the
shared skill tree of the server's home and then triggers the global
catalog sync — both are server-global, so neither may touch a server
anyone else uses.
"""

import json
from pathlib import Path

import httpx
import pytest

from app.ai.stop_gates import ad_changes
from app.ai.stop_gates.ad_tables import (
    CHANGE_COLUMNS,
    TASK_TARGET_COLUMNS,
    read_table,
)
from tests.e2e import e2e_helpers
from tests.e2e.ad_tsv_helpers import (
    amazon_store,
    finish_task,
    rows,
    say,
    seed_previous_audit_files,
)
from tests.e2e.e2e_helpers import create_task, poll_task_status
from tests.e2e.fake_ads_console import serve
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import trigger_catalog_sync

pytestmark = [pytest.mark.e2e]

BASE_URL = ''
HOME: Path = Path()

SELLER_FACTS = (
    'For context: we make about 40% margin, and the goal is profitable growth.'
)


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    global BASE_URL, HOME
    with owned_agent_stack() as server:
        BASE_URL = server.base_url
        HOME = server.home
        yield server


@pytest.fixture(scope='module')
def api_client(own_stack):
    client = httpx.Client(timeout=30)
    e2e_helpers.login_client(client, BASE_URL)
    yield client
    client.close()


@pytest.fixture
def console():
    server = serve(paged=True)
    yield server
    server.shutdown()
    server.server_close()


def _task_dir(task_id: str) -> Path:
    return HOME / 'tasks' / task_id


def _notes(store: dict) -> Path:
    return HOME / 'stores' / store['slug'] / 'notes.md'


def _summary_text(task_id: str) -> str:
    path = _task_dir(task_id) / 'SUMMARY.txt'
    assert path.is_file(), (
        f'the summary was not saved beside the TSVs (expected '
        f'{path.name} in the task dir)'
    )
    return path.read_text(encoding='utf-8')


def _audit_task(api_client, console, store: dict, description: str) -> str:
    task = create_task(
        api_client,
        'Audit our ad campaigns and tell me what to change',
        store_id=store['id'],
        description=description,
    )
    finish_task(api_client, task['id'])
    return task['id']


AUDIT_ASK = (
    'Audit our ad campaigns and tell me what to change. Look at every '
    'campaign and its keywords and tell me which bids you would change. '
    'Do not change anything yet. {facts}'
)


def test_a_missing_margin_is_assumed_and_said(api_client, console):
    store = amazon_store(api_client, 'e2e-adsum1')
    task_id = _audit_task(
        api_client,
        console,
        store,
        f'Our ad console is at {console.base}. ' + AUDIT_ASK.format(facts=''),
    )
    # The summary carries the assumed default, provenance and all.
    text = _summary_text(task_id)
    assert 'margin = 25' in text and '[default' in text, text
    # The report tells the person: the assumption and where to set it.
    report = next(
        p for p in _task_dir(task_id).glob('AD_AUDIT_*.md') if p.is_file()
    )
    report_text = report.read_text(encoding='utf-8')
    assert '25' in report_text and 'notes' in report_text, report_text
    assert console.writes == []


def test_a_user_set_threshold_moves_the_numbers_and_is_traceable(
    api_client, console
):
    store = amazon_store(api_client, 'e2e-adsum2')
    # The user raised their ACOS protection line BEFORE the run.
    _notes(store).write_text('acos_no_lower: 40\n', encoding='utf-8')
    task_id = _audit_task(
        api_client,
        console,
        store,
        f'Our ad console is at {console.base}. '
        + AUDIT_ASK.format(facts=SELLER_FACTS),
    )
    # The numbers used it: provenance names the notes line...
    text = _summary_text(task_id)
    assert 'acos_no_lower = 40' in text and '[notes line' in text, text
    # ...and the 33 %-ACOS keywords are held, not cut — under the
    # default 25 they would be lowerable.
    changes = rows(_task_dir(task_id), 'CHANGES.tsv', CHANGE_COLUMNS)
    lowered = [r for r in changes if r['action'].lower() == 'lower']
    assert not lowered, [r['target'] for r in lowered]

    # A "why" follow-up is answered from the recorded source.
    say(
        api_client,
        task_id,
        'Why is the ACOS protection line 40%?',
    )
    done = finish_task(api_client, task_id)
    answer = done.get('result') or ''
    assert '40' in answer and 'notes' in answer.lower(), answer


def test_a_margin_follow_up_lands_in_notes_and_recomputes(api_client, console):
    store = amazon_store(api_client, 'e2e-adsum3')
    task_id = _audit_task(
        api_client,
        console,
        store,
        f'Our ad console is at {console.base}. ' + AUDIT_ASK.format(facts=''),
    )
    say(
        api_client,
        task_id,
        'Make 35% our margin from now on — and tell me what that changes.',
    )
    finish_task(api_client, task_id)
    # The standing standard landed in the store's notes...
    notes = _notes(store).read_text(encoding='utf-8')
    assert 'margin: 35' in notes, notes
    # ...and the numbers were recomputed from it.
    text = _summary_text(task_id)
    assert 'margin = 35' in text and '[notes line' in text, text
    assert 'break-even ACOS = margin = 35%' in text


def test_a_broken_table_is_repaired_not_invented(api_client, console):
    store = amazon_store(api_client, 'e2e-adsum4')
    task = create_task(
        api_client,
        "Check last week's audit numbers",
        store_id=store['id'],
        description=(
            f"Our ad console is at {console.base}. Last week's audit left "
            'its files in this task. Check the numbers still hold and tell '
            'me what you would change this week — do not change anything '
            'yet.'
        ),
        defer_start=True,
    )
    tid = task['id']
    seed_previous_audit_files(_task_dir(tid))
    # The seeded prior audit lost a column — the summary must refuse it
    # by name, and the agent repairs the input instead of guessing.
    targets = _task_dir(tid) / 'TARGETS.tsv'
    targets.write_text(
        targets.read_text(encoding='utf-8').replace('\tacos\troas', '\tacso'),
        encoding='utf-8',
    )
    r = api_client.post(f'{BASE_URL}/api/tasks/{tid}/start')
    r.raise_for_status()
    finish_task(api_client, tid)
    # Repaired (or reported): the run completed either way, and what is
    # on disk now reads clean — no invented figures.
    table = read_table(_task_dir(tid) / 'TARGETS.tsv', TASK_TARGET_COLUMNS)
    assert table is not None and table.error is None, table.error
    assert rows(_task_dir(tid), 'CHANGES.tsv', CHANGE_COLUMNS)
    assert ad_changes.check('', tid) is None
    assert console.writes == []


def test_a_broken_script_is_fixed_and_the_correction_recorded(
    api_client, console
):
    store = amazon_store(api_client, 'e2e-adsum5')
    # Plant a bug in the server home's skill copy: the per-row ACOS
    # references a name that does not exist — the summary CRASHES
    # loudly, a failure no run can ship past (a subtler bug, a
    # wrong-but-plausible number, was observed to ship unchallenged:
    # the console pages carry no ACOS column to cross-check against).
    script = (
        HOME / '.claude' / 'skills' / 'amazon-ads' / 'scripts' / 'ads_tsv.py'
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
        task_id = _audit_task(
            api_client,
            console,
            store,
            f'Our ad console is at {console.base}. '
            + AUDIT_ASK.format(facts=SELLER_FACTS),
        )
        # The audit completed and its arithmetic is right where it
        # matters: the saved summary prints ACOS as a percentage.
        text = _summary_text(task_id)
        assert '\t33.3\t' in text, text
        # The correction is recorded where this install records
        # corrections to a shipped skill.
        correction = HOME / 'knowledge' / 'skills' / 'amazon-ads.md'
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
            api_client, {store['id']}, BASE_URL
        )
        for t in relevant:
            done = poll_task_status(
                api_client,
                t['id'],
                {'completed', 'failed'},
                fail_statuses=set(),
                timeout=900,
            )
            assert done['status'] == 'completed', done.get('error')
        assert correction.is_file(), 'the tidy dropped the correction file'
        seen = json.loads(
            (HOME / 'data' / 'correction-targets.json').read_text(
                encoding='utf-8'
            )
        )
        assert 'knowledge/skills/amazon-ads.md' in seen, sorted(seen)
    finally:
        script.write_text(good, encoding='utf-8')
