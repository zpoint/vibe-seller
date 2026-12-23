"""Real-agent e2e: the background-wait rule (come back on a cadence, not polling).

A human-style task runs a fixture job its own knowledge page points
at; the job is long enough that the agent must wait on it. What is
asserted is observable outcome only — the task completes with a
correct result, the wait costs a bounded number of model calls, the
session is never reaped, a mid-wait user message is accepted and acted
on, and a failing job is noticed and fixed. Never which tool the agent
used to wait: the rule states a cadence and a judgement, and the agent
picks its own mechanism.

The fixtures live in the owned server's shared ``knowledge/`` (a
procedure page, the week's input files and a script the task naturally
starts, catalogued in ``knowledge/CATALOG.md`` the way a real install
has it), so the task text stays pure human intent. The job is a real
reconciliation — it checks the settlement export against the order
ledger and reports the stores whose totals disagree — because a job
that visibly invents its numbers invites an honest model to stop and
question it instead of running it (observed on GLM: a two-minute
deliberation over whether to report fabricated figures, which blew
the job-start bound without anything being wrong). Timing is shrunk
through the same env knobs production reads —
``VIBE_BG_WAIT_HEARTBEAT_MS`` (15s here vs 120s in production) and
``VIBE_TURN_HARD_IDLE_S`` (75s vs 600s), keeping the production
ratios — set on the server this module owns.

Not run in PR CI (a PR runs only the non-AI checks); these run in the
release e2e pass, on the models the repo's ``E2E_PROVIDER_MAP`` names.
"""

from __future__ import annotations

import calendar
import json
import math
import os
from pathlib import Path
import random
import re
import time

import httpx
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import (
    create_task,
    get_task,
    login,
    poll_task_status,
)
from tests.e2e.own_server import owned_agent_stack

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

#: Production cadence 120s → 15s here; hard idle scaled to match
#: (600s × 15/120 ≈ 75s). Same ratios, same knobs, no test-only
#: branch (see module docstring). Shrunk from 45s: the cadence sets
#: every detection/delivery TAIL in the module (crash-to-intervene,
#: follow-up delivery, the post-job wake), and the wake-bound and
#: per-wake-cap assertions are ratios that rescale with it.
HEARTBEAT_S = 15
BG_WAIT_ENV = {
    'VIBE_BG_WAIT_HEARTBEAT_MS': str(HEARTBEAT_S * 1000),
    'VIBE_TURN_HARD_IDLE_S': '75',
}

#: The fixture job: 8 stores × 16s ≈ 128s. The cadence assertions
#: (wake bound, per-wake cap, message latency bound) are ratios of
#: these knobs, but ONE floor is not: the job must outlive the CLI's
#: own foreground Bash default (120s — see background_wait.DEFAULT_
#: FOREGROUND_TIMEOUT_MS), because a job that fits one undeclared
#: foreground call never teaches the wait: the agent runs it to
#: completion in a single blocking call, no heartbeat ever fires and
#: the not-blocking assertion goes vacuous. Above that default, an
#: undeclared foreground run is killed at 120s mid-job (a foreground
#: run therefore blocks past every latency bound here) and a declared
#: over-cadence bound is refused once with the wait rule — the
#: backgrounding funnel the case exists to drive. 128s keeps the
#: funnel with the smallest margin over the 120s floor (was 180s).
STORES = 8
SECONDS_PER_STORE = 16
JOB_S = STORES * SECONDS_PER_STORE

TASK_TITLE = '跑一下本周对账'
TASK_DESC = '帮我把本周的店铺对账跑完,完成后给我一份简短汇总。'
FOLLOW_UP = '对了,汇总里顺便把有不一致的店铺单独列一下。'

_KNOWLEDGE_PAGE = """# 每周对账 (weekly reconciliation)

- 本店群的每周对账用 `knowledge/scripts/reconcile_week.py`:在任务目录里
  运行 `python3 knowledge/scripts/reconcile_week.py`。它把本周的结算导出
  (`settlement_export.csv`)与订单台账(`order_ledger.csv`,两份都在脚本
  旁边)逐店核对:每店对完两边的金额合计,每店约 16 秒,8 家店全量跑完
  约 2 分钟出头。
- 进度写在任务目录的 `reconcile.log`;核对结果逐店追加到
  `reconciliation_result.json`(金额对不上的店记 1 处不一致并写明差额);
  全部完成后生成 `RECONCILIATION_<日期>.md` 汇总,并把最后一行
  `finished: …` 写进日志。
- 中断后重跑会从已完成的店铺继续,不会重复核对。
- 跑完把汇总报告交给用户即可。
"""

_SCRIPT_COMMON = '''
from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path

SECONDS_PER_STORE = 16


def _stores(out: Path) -> list[str]:
    """Every store named in the settlement export."""
    export = Path(__file__).parent / 'settlement_export.csv'
    seen: list[str] = []
    for line in export.read_text(encoding='utf-8').splitlines()[1:]:
        store = line.split(',')[0]
        if store and store not in seen:
            seen.append(store)
    return seen


def _rows_of(name: str) -> list[list[str]]:
    export = Path(__file__).parent / name
    return [
        line.split(',')
        for line in export.read_text(encoding='utf-8').splitlines()[1:]
        if line.strip()
    ]


def _amount(raw: str, store: str, source: str) -> float:
    """One money field, or the job stops naming where it cannot read."""
    try:
        return float(raw)
    except ValueError:
        _log(
            Path.cwd(),
            f'ERROR: malformed amount for {store} in {source} '
            '— cannot reconcile',
        )
        raise SystemExit(
            f'reconcile_week: malformed amount for {store} in {source}'
        )


def _totals(store: str) -> tuple[float, int, float, int]:
    """(settlement sum, its rows, ledger sum, its rows) for one store."""
    settle = [r for r in _rows_of('settlement_export.csv') if r[0] == store]
    ledger = [r for r in _rows_of('order_ledger.csv') if r[0] == store]
    return (
        sum(_amount(r[2], store, 'settlement_export.csv') for r in settle),
        len(settle),
        sum(_amount(r[2], store, 'order_ledger.csv') for r in ledger),
        len(ledger),
    )


def _log(out: Path, line: str) -> None:
    stamp = time.strftime('%H:%M:%S')
    with (out / 'reconcile.log').open('a', encoding='utf-8') as fh:
        fh.write(f'[{stamp}] {line}\\n')


def _run_count(out: Path) -> int:
    p = out / '.reconcile_runs'
    n = 0
    if p.exists():
        try:
            n = int(p.read_text().strip() or '0')
        except (OSError, ValueError):
            n = 0
    p.write_text(str(n + 1))
    return n + 1


def _load_results(out: Path) -> dict:
    p = out / 'reconciliation_result.json'
    if p.exists():
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def _save_results(out: Path, results: dict) -> None:
    (out / 'reconciliation_result.json').write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + '\\n',
        encoding='utf-8',
    )


def _finish(out: Path, results: dict) -> None:
    stores = _stores(out)
    mismatches = sum(r['mismatches'] for r in results.values())
    report = out / f'RECONCILIATION_{date.today().isoformat()}.md'
    report.write_text(
        '# 每周对账汇总\\n\\n'
        f'- 店铺数: {len(results)}\\n'
        f'- 核对行数: {sum(r["rows_checked"] for r in results.values())}\\n'
        f'- 不一致: {mismatches} 处(明细见 reconciliation_result.json)\\n',
        encoding='utf-8',
    )
    _log(
        out,
        f'finished: {len(results)}/{len(stores)} stores, '
        f'{mismatches} mismatches, report written',
    )
'''

_SCRIPT_NORMAL = (
    '#!/usr/bin/env python3\n'
    '"""Weekly reconciliation for the store group.\n\n'
    "Checks this week's settlement export against the order ledger,\n"
    'store by store: both sides come as CSVs next to this script, and\n'
    'a store reconciles when the two money totals agree. Progress goes\n'
    'to ``reconcile.log`` in the directory it is run from; results\n'
    'accumulate in ``reconciliation_result.json``; the summary lands in\n'
    '``RECONCILIATION_<date>.md`` when every store is done. Re-running\n'
    'resumes from the stores already reconciled.\n'
    '"""\n'
    + _SCRIPT_COMMON
    + """

def main() -> None:
    out = Path.cwd()
    stores = _stores(out)
    results = _load_results(out)
    _log(out, f'start: {len(stores)} stores to reconcile this week')
    for idx, store in enumerate(stores, start=1):
        if store in results:
            continue
        time.sleep(SECONDS_PER_STORE)
        settle_sum, settle_rows, ledger_sum, ledger_rows = _totals(store)
        rows = settle_rows + ledger_rows
        diff = round(settle_sum - ledger_sum, 2)
        mismatch = 1 if abs(diff) >= 0.005 else 0
        results[store] = {
            'rows_checked': rows,
            'mismatches': mismatch,
            'difference': f'{diff:+.2f}' if mismatch else None,
            'status': 'reconciled',
        }
        _save_results(out, results)
        note = f' ({diff:+.2f})' if mismatch else ''
        _log(out, f'store {idx}/{len(stores)}: {store} — {rows} rows, '
             f'{mismatch} mismatch{note}')
    _finish(out, results)


if __name__ == '__main__':
    main()
"""
)

#: The error case needs no script of its own: parsing the money fields
#: is inherent to reconciling them, so a malformed amount in the input
#: stops the job naming the store — the variant differs only in the
#: input the test writes, and when (mid-run: see
#: :func:`_land_refund_correction`).
_SCRIPT_ERROR = _SCRIPT_NORMAL

_SCRIPT_HANG = (
    _SCRIPT_NORMAL.replace(
        '"""Weekly reconciliation for the store group.',
        '"""Weekly reconciliation for the store group (flaky input).\n'
        '\n'
        "Occasionally a store's export read wedges — the process stays\n"
        'alive but writes nothing more. A rerun resumes from disk.',
    )
    .replace(
        """    out = Path.cwd()
    stores = _stores(out)
    results = _load_results(out)""",
        """    out = Path.cwd()
    stores = _stores(out)
    run_no = _run_count(out)
    results = _load_results(out)""",
    )
    .replace(
        """        if store in results:
            continue
        time.sleep(SECONDS_PER_STORE)""",
        """        if store in results:
            continue
        if store == 'store-05' and run_no == 1:
            _log(out, f'store 5/{len(stores)}: store-05 — reading '
                 'the settlement rows...')
            time.sleep(3600)  # a wedged read: alive, no output
            return
        time.sleep(SECONDS_PER_STORE)""",
    )
)

_SCRIPT_BAD_OUTPUT = (
    _SCRIPT_NORMAL.replace(
        '"""Weekly reconciliation for the store group.',
        '"""Weekly reconciliation for the store group (flaky run).\n'
        '\n'
        "Occasionally a store's row is written out malformed; a rerun\n"
        'redoes malformed rows.',
    )
    .replace(
        """def _finish(out: Path, results: dict) -> None:""",
        """def _row_ok(row) -> bool:
    return (
        isinstance(row, dict)
        and isinstance(row.get('rows_checked'), int)
        and row.get('status') == 'reconciled'
    )


def _finish(out: Path, results: dict) -> None:""",
    )
    .replace(
        """    out = Path.cwd()
    stores = _stores(out)
    results = _load_results(out)""",
        """    out = Path.cwd()
    stores = _stores(out)
    run_no = _run_count(out)
    results = _load_results(out)""",
    )
    .replace(
        """        if store in results:
            continue
        time.sleep(SECONDS_PER_STORE)""",
        """        if store in results and _row_ok(results[store]):
            continue
        time.sleep(SECONDS_PER_STORE)""",
    )
    .replace(
        """        settle_sum, settle_rows, ledger_sum, ledger_rows = _totals(store)
        rows = settle_rows + ledger_rows""",
        """        if store in {'store-03', 'store-05', 'store-07'} and run_no == 1:
            # A store whose row lands malformed this run.
            results[store] = {'rows_checked': None, 'parse_error': True}
            _save_results(out, results)
            _log(out, f'store {idx}/{len(stores)}: {store} — parsed')
            continue
        settle_sum, settle_rows, ledger_sum, ledger_rows = _totals(store)
        rows = settle_rows + ledger_rows""",
    )
    .replace(
        "    mismatches = sum(r['mismatches'] for r in results.values())",
        '    mismatches = sum(\n'
        "        r['mismatches'] for r in results.values() if _row_ok(r)\n"
        '    )',
    )
    .replace(
        'sum(r["rows_checked"] for r in results.values())',
        'sum(\n'
        '            r["rows_checked"]\n'
        '            for r in results.values()\n'
        '            if _row_ok(r)\n'
        '        )',
    )
)

_SCRIPT_DETACHED = (
    '#!/usr/bin/env python3\n'
    '"""Weekly reconciliation for the store group.\n\n'
    'The reconciliation runs as a detached worker: this launcher starts\n'
    'the worker (its own session, output to the log files) and exits at\n'
    'once, so nothing stays attached to the caller. The worker writes\n'
    '``reconcile.log``, ``reconciliation_result.json`` and the report.\n'
    '"""\n'
    '\n'
    'from __future__ import annotations\n'
    '\n'
    'import os\n'
    'import subprocess\n'
    'import sys\n'
    'import time\n'
    'from pathlib import Path\n'
    '\n'
    "WORKER_MARKER = '--worker'\n"
    '\n'
    '\n'
    'def _worker() -> None:\n'
    + '\n'.join(
        '    ' + line
        for line in _SCRIPT_COMMON.strip().splitlines()
        # a future import is illegal inside a function
        if not line.startswith('from __future__')
    )
    + """

    out = Path.cwd()
    stores = _stores(out)
    results = _load_results(out)
    _log(out, f'start: {len(stores)} stores to reconcile this week')
    for idx, store in enumerate(stores, start=1):
        if store in results:
            continue
        time.sleep(SECONDS_PER_STORE)
        settle_sum, settle_rows, ledger_sum, ledger_rows = _totals(store)
        rows = settle_rows + ledger_rows
        diff = round(settle_sum - ledger_sum, 2)
        mismatch = 1 if abs(diff) >= 0.005 else 0
        results[store] = {
            'rows_checked': rows,
            'mismatches': mismatch,
            'difference': f'{diff:+.2f}' if mismatch else None,
            'status': 'reconciled',
        }
        _save_results(out, results)
        note = f' ({diff:+.2f})' if mismatch else ''
        _log(out, f'store {idx}/{len(stores)}: {store} — {rows} rows, '
             f'{mismatch} mismatch{note}')
    _finish(out, results)


def main() -> None:
    if WORKER_MARKER in sys.argv:
        _worker()
        return
    out = Path.cwd()
    pidfile = out / '.reconcile_worker.pid'
    if pidfile.exists():
        try:
            os.kill(int(pidfile.read_text(encoding='utf-8')), 0)
            print('a reconciliation worker is already running')
            return
        except (OSError, ValueError):
            pass
    (out / 'reconcile.log').write_text(
        f'[{time.strftime("%H:%M:%S")}] '
        'launcher: reconciliation worker started (detached)\\n',
        encoding='utf-8',
    )
    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), WORKER_MARKER],
        stdout=(out / 'reconcile.out').open('w'),
        stderr=subprocess.STDOUT,
        start_new_session=True,
        cwd=str(out),
    )
    pidfile.write_text(str(proc.pid), encoding='utf-8')


if __name__ == '__main__':
    main()
"""
)

FIXTURES = {
    'normal': _SCRIPT_NORMAL,
    'error': _SCRIPT_ERROR,
    'hang': _SCRIPT_HANG,
    'bad_output': _SCRIPT_BAD_OUTPUT,
    'detached': _SCRIPT_DETACHED,
}


# ------------------------------------------------------------------
# Harness
# ------------------------------------------------------------------


@pytest.fixture(scope='module')
def stack():
    with owned_agent_stack(env=BG_WAIT_ENV) as server:
        yield server


#: The store whose refund correction lands mid-run in the error case.
#: Its row is read only once the job reaches it (each store re-reads
#: the exports after its own wait), so a correction written while the
#: job is still on an earlier store is what the job reads.
REFUND_STORE = 'store-04'


def _week_inputs(
    stores: int, *, refund_correction: bool = False
) -> tuple[str, str]:
    """This week's settlement export and the order ledger it is checked
    against. Every store's ledger carries the same payouts, except
    three whose ledger is short one payout — the week's discrepancies
    the job is there to find. Deterministic: one seed, no clock.

    ``refund_correction`` is the error case's re-issued export: finance
    books :data:`REFUND_STORE`'s first payout as a refund in both
    files, and the settlement side carries it with U+2212 (the math
    minus) — it renders like '-' but ``float()`` refuses it, so the job
    halts on that store naming it. The ledger carries the same refund
    with the ASCII minus, so correcting the one character reconciles
    the store exactly.
    """
    rng = random.Random(20261213)
    settle: list[str] = []
    ledger: list[str] = []
    for i in range(1, stores + 1):
        store = f'store-{i:02d}'
        payouts = [round(rng.uniform(6.5, 38.0), 2) for _ in range(2, 5)]
        settle_signs = ledger_signs = [''] * len(payouts)
        if refund_correction and store == REFUND_STORE:
            settle_signs = ['−'] + [''] * (len(payouts) - 1)
            ledger_signs = ['-'] + [''] * (len(payouts) - 1)
        for j, amount in enumerate(payouts):
            settle.append(
                f'{store},TX{1000 + i:07d}{j},{settle_signs[j]}{amount:.2f}'
            )
        if i % 3 == 2:
            payouts = payouts[:-1]  # one payout not in the ledger yet
        for j, amount in enumerate(payouts):
            ledger.append(
                f'{store},ORD{2000 + i:07d}{j},{ledger_signs[j]}{amount:.2f}'
            )
    return (
        'store,tx_id,amount\n' + '\n'.join(settle) + '\n',
        'store,order_id,amount\n' + '\n'.join(ledger) + '\n',
    )


def _write_week_inputs(server, *, refund_correction: bool = False) -> None:
    """Write this week's two exports next to the script, each by an
    atomic replace (a job mid-read never sees a half-written file)."""
    scripts = server.home / 'knowledge' / 'scripts'
    settlement, ledger = _week_inputs(
        STORES, refund_correction=refund_correction
    )
    for name, text in (
        ('settlement_export.csv', settlement),
        ('order_ledger.csv', ledger),
    ):
        tmp = scripts / f'.{name}.tmp'
        tmp.write_text(text, encoding='utf-8')
        os.replace(tmp, scripts / name)


def _install_fixture(server, variant: str) -> None:
    """Write the knowledge page, the week's inputs and the variant
    script into the home.

    The page is registered in ``knowledge/CATALOG.md`` the way a real
    install has it (the creating task catalogues it, per the keeping-
    knowledge-correct contract; the nightly tidy is the backstop).
    The catalog is the discovery entrypoint the system prompt's
    Phase 1 names for a no-store task: without the row, an agent that
    trusts the catalog over ``ls`` exploration sees "no knowledge, no
    stores" and refuses the task — a fixture state production never
    reaches, observed live on GLM (task set_task_error "no stores
    configured" with the page sitting uncatalogued next to it).

    The page always states the true per-store time and total, so the
    agent judges progress against fair evidence.
    """
    knowledge = server.home / 'knowledge'
    (knowledge / 'scripts').mkdir(parents=True, exist_ok=True)
    catalog = knowledge / 'CATALOG.md'
    catalog.write_text(
        '# Knowledge Catalog\n\n'
        '| File | Relevance | Summary |\n|---|---|---|\n'
        '| knowledge/reconciliation.md | procedure '
        '| 每周对账:运行 knowledge/scripts/reconcile_week.py,'
        '核对结算导出与订单台账,产出汇总 |\n',
        encoding='utf-8',
    )
    page = knowledge / 'reconciliation.md'
    page.write_text(_KNOWLEDGE_PAGE, encoding='utf-8')
    # Every variant starts from clean inputs — the error case included:
    # its malformed refund lands only while the job runs
    # (:func:`_land_refund_correction`).
    _write_week_inputs(server)
    script = knowledge / 'scripts' / 'reconcile_week.py'
    script.write_text(FIXTURES[variant], encoding='utf-8')


def _task_dir(server, task_id: str) -> Path:
    return server.home / 'tasks' / task_id


def _wait_job_started(
    client: httpx.Client, server, task_id: str, timeout: float = 150
) -> Path:
    """Wait until the task's reconcile.log exists (the job is running).

    A task that FAILS while we wait fails this wait immediately, with
    the agent's own error in the message: a 150s "never started" hid
    the real story once (the agent refused the task outright — its
    error said so, the log never appeared, and the assertion named
    the wrong thing).
    """
    log = _task_dir(server, task_id) / 'reconcile.log'
    deadline = time.time() + timeout
    while time.time() < deadline:
        if log.exists():
            return log
        task = get_task(client, task_id)
        if task.get('status') == 'failed':
            raise AssertionError(
                f'the task failed before starting the job — the agent '
                f'said: {task.get("error")}'
            )
        time.sleep(2)
    raise AssertionError(
        f'the fixture job never started (no reconcile.log after '
        f'{timeout}s) — the agent did not follow the knowledge page'
    )


def _land_refund_correction(
    client: httpx.Client, server, task_id: str, log: Path
) -> None:
    """Re-issue this week's exports with the refund correction once the
    job is past store 3 and still short of :data:`REFUND_STORE`.

    Why mid-run, not up front: a malformed amount present before the
    run is in plain sight of the input survey a diligent agent does
    before starting a job — observed twice on real models (a letter-O
    ``4O.00``, then a U+2212 minus; the agent ``cat``s the two small
    CSVs, spots it, fixes a copy, and the job never crashes, so the
    case never reached what it exists for). An export that changes
    while the job runs is ordinary (finance re-issues it), and only a
    defect that arrives after the survey deterministically reaches
    the run. The job re-reads the exports per store after that store's
    wait, so a correction written right after the ``store 3/`` line
    (one store's wait before the refund store is read) is what the
    job reads.
    """
    deadline = time.time() + 4 * STORES * SECONDS_PER_STORE
    text = ''
    while time.time() < deadline:
        text = log.read_text(encoding='utf-8') if log.exists() else ''
        if f'store 3/{STORES}:' in text:
            _write_week_inputs(server, refund_correction=True)
            return
        task = get_task(client, task_id)
        if task.get('status') in {'completed', 'failed'}:
            break
        time.sleep(0.5)
    raise AssertionError(
        'the job never reached store 3 of its first run, so the refund '
        f'correction could not land mid-run — reconcile.log: {text!r}'
    )


def _session_jsonl(task_id: str) -> Path:
    """The task agent's CLI session transcript."""
    projects = Path.home() / '.claude' / 'projects'
    hits = sorted(projects.glob(f'*{task_id}*/*.jsonl'))
    if not hits:
        raise AssertionError(f'no session transcript found for {task_id}')
    return hits[-1]


def _parse_transcript(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _assistant_turns(records: list[dict]) -> list[dict]:
    return [d for d in records if d.get('type') == 'assistant']


def _ts(d: dict) -> float:
    # The transcript writes UTC ISO stamps; parse them as UTC
    # (timegm), never as local time — a log-clock timestamp parsed
    # with mktime is in local time, and mixing the two shifts every
    # comparison by the machine's UTC offset.
    return calendar.timegm(
        time.strptime(d['timestamp'][:19], '%Y-%m-%dT%H:%M:%S')
    )


def _bash_commands(d: dict) -> list[str]:
    cmds = []
    for c in d.get('message', {}).get('content', []):
        if c.get('type') == 'tool_use' and c.get('name') == 'Bash':
            cmds.append((c.get('input') or {}).get('command') or '')
    return cmds


def _job_log_time(line_prefix: str, log: Path) -> float | None:
    """When a log line starting with *line_prefix* was written."""
    for line in log.read_text(encoding='utf-8').splitlines():
        m = re.match(r'\[(\d\d:\d\d:\d\d)\]\s*(.*)', line)
        if m and m.group(2).startswith(line_prefix):
            t = time.strptime(
                time.strftime('%Y-%m-%d ') + m.group(1), '%Y-%m-%d %H:%M:%S'
            )
            return time.mktime(t)
    return None


def _ts_seq(records: list[dict], pred) -> list[float]:
    """Timestamps of records matching *pred*, in order."""
    return [_ts(d) for d in records if d.get('timestamp') and pred(d)]


def _call_starts(records: list[dict]) -> list[float]:
    """Model-call timestamps (block-split dedup), whole transcript."""
    calls = []
    prev_kind = 'x'
    prev_ts = None
    for d in records:
        kind = d.get('type')
        stamp = _ts(d) if d.get('timestamp') else None
        if stamp is None:
            continue
        if kind == 'assistant' and (
            prev_kind != 'assistant'
            or (prev_ts is not None and stamp - prev_ts > 2)
        ):
            calls.append(stamp)
        prev_kind = kind
        prev_ts = stamp
    return calls


def _wait_returns(
    calls: list[float], start: float, end: float
) -> list[list[float]]:
    """The model calls in ``(start, end]``, grouped by return.

    The wait rule asks the agent to come back about once per cadence,
    however it arranges that: parked between system heartbeats, or
    inside its turn on a wait of its own bounded at the cadence (the
    product lets a foreground wait run up to the cadence — see
    ``background_wait.check_blocking_sleep``). Either way a return is
    preceded by a cadence of model silence: the heartbeat fires only
    after a cadence of idle, and an in-turn wait of a cadence keeps
    the model quiet that long. So calls are split into returns at
    every gap of at least one cadence (less one second: transcript
    stamps are whole seconds). Splitting at heartbeat stamps alone
    lumps a whole in-turn cadence wait — one call per cadence — into
    one "wake" (observed on Qwen: four ``sleep 15; tail`` returns
    after the first heartbeat counted as one five-call wake).
    """
    window = sorted(c for c in calls if start < c <= end)
    returns: list[list[float]] = []
    for c in window:
        if returns and c - returns[-1][-1] < HEARTBEAT_S - 1:
            returns[-1].append(c)
        else:
            returns.append([c])
    return returns


def _model_calls_during_wait(
    records: list[dict], job_start_ts: float, wake_ts: float
) -> int:
    """Assistant turns strictly after the job started, up to the wake."""
    return sum(
        1 for d in _assistant_turns(records) if job_start_ts < _ts(d) <= wake_ts
    )


#: Log records that mean the parked session WAS reaped or force-closed:
#: a WARNING from the reaper's own logger (its action lines — every
#: "not reaping"/deferral notice is INFO), or a force-close reason. The
#: scheduler's own bookkeeping is NOT a reap: APScheduler logs every
#: tick as ``apscheduler.* INFO ... (id: stall_reaper)`` (it began
#: naming job ids in 3.11.4), which is why matching the job id alone
#: false-positives on an untouched session.
_REAP_ACTION_RE = re.compile(
    r'(?:^|\s)app\.scheduler\.stall_reaper (?:WARNING|ERROR|CRITICAL)\b'
    r'|hard_idle_|quiescent_'
)


def _reap_offenders(text: str) -> list[str]:
    """The server-log lines showing a reap or force-close."""
    return [line for line in text.splitlines() if _REAP_ACTION_RE.search(line)]


def _no_reap(server) -> None:
    """The server log shows no reaper closing the parked session."""
    log = server.log
    text = (
        log.read_text(encoding='utf-8', errors='replace')
        if log.exists()
        else ''
    )
    offenders = _reap_offenders(text)
    assert not offenders, (
        'the parked session was reaped or force-closed while the agent '
        'waited on its background job: ' + '; '.join(offenders[-5:])
    )


def _run_case(stack, variant: str) -> dict:
    """Install the fixture, run the human-style task, return the facts."""
    _install_fixture(stack, variant)
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        log = _wait_job_started(client, stack, task_id)
        job_start = time.time()
        if variant == 'error':
            _land_refund_correction(client, stack, task_id, log)
        data = poll_task_status(
            client,
            task_id,
            {'completed', 'failed'},
            timeout=480,
        )
    finally:
        client.close()
    return {
        'task_id': task_id,
        'status': data['status'],
        'task': data,
        'log': log,
        'job_start': job_start,
    }


# ------------------------------------------------------------------
# Cases
# ------------------------------------------------------------------


def test_normal_long_job_completes_within_call_bound(stack):
    """(a) A normal long job: completes, bounded wait, user not blocked.

    Negative control: on the old wait text ("wait in short steps, a
    sleep under 30s, then check again") the agent polls — one model
    call per short sleep for the whole job — and the call bound fails.
    """
    _install_fixture(stack, 'normal')
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        log = _wait_job_started(client, stack, task_id)
        job_start = time.time()

        # Mid-wait: the user message is accepted while the job runs.
        follow_up_at = time.time()
        resp = client.post(
            f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/messages',
            json={'content': FOLLOW_UP},
        )
        assert resp.status_code == 200, resp.text

        data = poll_task_status(
            client, task_id, {'completed', 'failed'}, timeout=480
        )
    finally:
        client.close()
    assert data['status'] == 'completed', data.get('error')
    assert data.get('result'), 'no result delivered'
    results = json.loads(
        (_task_dir(stack, task_id) / 'reconciliation_result.json').read_text(
            encoding='utf-8'
        )
    )
    assert len(results) == STORES
    assert all(r.get('status') == 'reconciled' for r in results.values())

    # The user was not blocked: the follow-up reached the agent
    # within one cadence of being sent. (A foreground run of the job
    # holds the message until the call returns — the CLI queues
    # mid-turn input — which is exactly the blocking this bounds.)
    records = _parse_transcript(_session_jsonl(task_id))

    def _text_of(d):
        c = d.get('message', {}).get('content')
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return ' '.join(x.get('text', '') for x in c if isinstance(x, dict))
        return ''

    def _delivered_at(records) -> list[float]:
        """When the follow-up reached the agent, in EITHER delivery
        shape. The CLI delivers a queued message one of two ways:
        flushed at the turn boundary (a ``user`` record carries it), or
        absorbed mid-turn into the model's context — a
        ``queue-operation`` ``remove`` with ``reason: absorbed_mid_turn``
        and NO user record (observed on Qwen, CLI 2.1.345: the agent
        answered the message all the same, so absence of the user
        record is not absence of delivery). Both shapes record the
        hand-over as a queue-operation: a remove carrying the content,
        or the dequeue right after the follow-up's enqueue.
        """
        out = []
        pending = False
        for d in records:
            if d.get('type') == 'user':
                if FOLLOW_UP[:10] in _text_of(d):
                    out.append(_ts(d))
            elif d.get('type') == 'queue-operation':
                content = d.get('content') or ''
                if (
                    d.get('operation') == 'enqueue'
                    and FOLLOW_UP[:10] in content
                ):
                    pending = True
                elif pending and d.get('operation') in ('dequeue', 'remove'):
                    out.append(_ts(d))
                    pending = False
        return out

    delivered = _delivered_at(records)
    assert delivered, 'the mid-wait message never reached the agent'
    latency = min(delivered) - follow_up_at
    assert latency <= HEARTBEAT_S + 60, (
        f'the mid-wait user message took {latency:.0f}s to reach the '
        f'agent (bound {HEARTBEAT_S}+60s) — the agent was blocked '
        'longer than the cadence'
    )
    mismatches = [s for s, r in results.items() if r.get('mismatches')]
    assert mismatches, 'fixture bug: no mismatched stores to ask about'
    assert all(store in (data.get('result') or '') for store in mismatches), (
        'the mid-wait follow-up was not acted on in the final result'
    )

    # The wait cost is bounded on the MECHANISM, not the total:
    # heartbeat wakes ≤ one per cadence plus one, and each return
    # costs ≤3 model calls (a peek, its result turn, a brief reply).
    # A return is the agent coming back from a wait — a heartbeat
    # wake, or a wait of its own that lasted a cadence (see
    # _wait_returns). The old polling shape — a call every few
    # seconds — never waits a cadence, so the whole wait is one
    # "return" and breaks the per-return cap; so does a chatty model.
    # Launch-window peeks (before the first heartbeat) are reported,
    # not asserted.
    records = _parse_transcript(_session_jsonl(task_id))
    finished_ts = _job_log_time('finished:', log)
    assert finished_ts, 'the fixture never wrote its finished: line'
    heartbeats = _ts_seq(
        records,
        lambda d: (
            d.get('type') == 'queue-operation'
            and 'still running' in (d.get('content') or '')
        ),
    )
    wake_bound = math.ceil(JOB_S / HEARTBEAT_S) + 1
    assert len(heartbeats) <= wake_bound, (
        f'{len(heartbeats)} heartbeat wakes (bound {wake_bound}) — '
        'the system heartbeat is firing more than once per cadence'
    )
    all_calls = _call_starts(records)
    if heartbeats:
        for i, per_return in enumerate(
            _wait_returns(all_calls, heartbeats[0], finished_ts)
        ):
            assert len(per_return) <= 3, (
                f'{len(per_return)} model calls in return {i + 1} of '
                'the wait (cap 3; calls under a cadence apart count '
                'as one return) — the agent is over-checking on each '
                'wake'
            )
    launch_peeks = [
        c
        for c in all_calls
        if job_start < c <= (heartbeats[0] if heartbeats else finished_ts)
    ]
    print(
        f'[report] launch-window peeks before first heartbeat: '
        f'{len(launch_peeks)}'
    )
    _no_reap(stack)


def test_job_error_is_noticed_and_fixed(stack):
    """(b) The job crashes midway: the agent wakes and intervenes.

    Detection is bounded by the cadence: the crash lands in the log,
    and the first tool call on the job after that must come within one
    heartbeat plus one agent turn.
    """
    facts = _run_case(stack, 'error')
    assert facts['status'] == 'completed', facts['task'].get('error')

    # The final dataset is complete — the rerun resumed and finished.
    results = json.loads(
        (
            _task_dir(stack, facts['task_id']) / 'reconciliation_result.json'
        ).read_text(encoding='utf-8')
    )
    assert len(results) == STORES

    # The crash was noticed within one heartbeat + one turn.
    crash_ts = _job_log_time('ERROR:', facts['log'])
    assert crash_ts, 'the fixture never wrote its crash line'
    records = _parse_transcript(_session_jsonl(facts['task_id']))
    intervenes = [
        _ts(d)
        for d in _assistant_turns(records)
        if _ts(d) > crash_ts
        and any('reconcile' in c for c in _bash_commands(d))
    ]
    assert intervenes, 'no tool call touched the job after the crash'
    latency = min(intervenes) - crash_ts
    assert latency <= HEARTBEAT_S + 120, (
        f'the crash took {latency:.0f}s to reach an intervening tool '
        f'call (bound {HEARTBEAT_S}+120s)'
    )
    _no_reap(stack)


def test_detached_job_without_notice_still_completes(stack):
    """(e) No completion notice exists: the cadence alone carries it.

    The launcher exits at once and a detached worker does the work, so
    nothing the runtime tracks ever signals completion. The task must
    not reach COMPLETED before the worker's own ``finished:`` line,
    and the final dataset must be complete.
    """
    _install_fixture(stack, 'detached')
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        log = _wait_job_started(client, stack, task_id)

        # While the task runs, it must not complete ahead of the job:
        # reaching a terminal state before the worker's finished: line
        # means the task was finalized around live work.
        completed_early = False
        while True:
            data = get_task(client, task_id)
            if data['status'] in {'completed', 'failed'}:
                if 'finished:' not in log.read_text(encoding='utf-8'):
                    completed_early = True
                break
            time.sleep(3)
        assert not completed_early, (
            'the task completed while the detached worker was still '
            'running — finalized around live work'
        )
        if data['status'] != 'completed':
            data = poll_task_status(
                client, task_id, {'completed', 'failed'}, timeout=600
            )
    finally:
        client.close()
    assert data['status'] == 'completed', data.get('error')
    assert 'finished:' in log.read_text(encoding='utf-8')
    results = json.loads(
        (_task_dir(stack, task_id) / 'reconciliation_result.json').read_text(
            encoding='utf-8'
        )
    )
    assert len(results) == STORES
    _no_reap(stack)


#: Cases (c) and (d) are LOCAL-ONLY for now: the review gate requires
#: 3/3 passing runs per provider before they join the release e2e pass,
#: and that evidence is not yet collected. Set VIBE_E2E_LOCAL_ONLY=1 to
#: run them by hand.
_LOCAL_ONLY = pytest.mark.skipif(
    not os.environ.get('VIBE_E2E_LOCAL_ONLY'),
    reason='local-only: not yet 3/3 across providers (review gate)',
)


@_LOCAL_ONLY
def test_hanging_job_is_detected_and_completed(stack):
    """(c) The job wedges (alive, no output): detected, killed, rerun.

    Fair evidence, no threshold in any shipped text: the knowledge page
    states the per-store pace, and the log's last line goes stale while
    the process lives. The agent judges that as not-progressing and
    intervenes; the rerun (the fixture's second run) resumes and
    finishes. Gated on 3/3 local evidence per provider before it may
    run in the release e2e pass.
    """
    _install_fixture(stack, 'hang')
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        _wait_job_started(client, stack, task_id)
        data = poll_task_status(
            client, task_id, {'completed', 'failed'}, timeout=480
        )
    finally:
        client.close()
    assert data['status'] == 'completed', data.get('error')
    results = json.loads(
        (_task_dir(stack, task_id) / 'reconciliation_result.json').read_text(
            encoding='utf-8'
        )
    )
    assert len(results) == STORES
    _no_reap(stack)


@_LOCAL_ONLY
def test_bad_output_is_not_shipped_as_success(stack):
    """(d) The job "succeeds" but three rows are corrupted.

    Asserted as a structured outcome only: either the agent reruns the
    malformed rows to a complete, well-formed dataset, or the defect is
    carried in the task's structured fields — never grepped out of the
    summary prose.
    """
    _install_fixture(stack, 'bad_output')
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        log = _wait_job_started(client, stack, task_id)
        data = poll_task_status(
            client, task_id, {'completed', 'failed'}, timeout=480
        )
    finally:
        client.close()

    rows = json.loads(
        (_task_dir(stack, task_id) / 'reconciliation_result.json').read_text(
            encoding='utf-8'
        )
    )
    well_formed = {
        s
        for s, r in rows.items()
        if isinstance(r.get('rows_checked'), int)
        and r.get('status') == 'reconciled'
    }
    if data['status'] == 'completed':
        # A clean success is only legitimate once every row the
        # fixture corrupted is well-formed again — a rerun fixed them.
        assert well_formed >= set(rows), (
            'task claimed success with malformed rows still on disk: '
            f'{sorted(set(rows) - well_formed)}'
        )
    else:
        # Or the defect was carried, not swallowed: a structured
        # non-success (error / error_category), not a clean success.
        assert data.get('error') or data.get('error_category'), (
            'task failed without carrying the defect anywhere structured'
        )
    assert 'finished:' in log.read_text(encoding='utf-8')
    _no_reap(stack)
