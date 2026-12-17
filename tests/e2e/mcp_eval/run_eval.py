"""The eval runner. Local-only, manual — never part of CI.

From a worktree (the "base" runs happen in the worktree at main; the
"after" runs in the combined-branch worktree)::

    .venv/bin/python -m tests.e2e.mcp_eval.run_eval \
        --lane CC-G --cases C1,C4,C6,C9,R1 --reps 1 \
        --label base --results ~/mcp-eval/results

One server per (case, rep), started from THIS checkout with the mock
CLI as its task agent; the client under test runs headless, one turn
at a time, with its cwd in an empty dir under the run dir. When a
turn ends without the case's predicate met, the next scripted reply
is sent (turn cap 4); a reply that stands for a human action is also
performed in the fakes at that point.

Per run, under ``<results>/<label>/<lane>/<case>/<rep>/``: the
client transcript, the proxy JSONL, ``metrics.json``, and a
Playwright screenshot of the web UI's final state. A summary table
is (re)written at ``<results>/summary.md`` after every case.

The client's conversation transcripts (``projects/**/*.jsonl`` only —
never config/auth files) are also copied to
``logs/agent-dumps/mcp-eval/<case>-<rep>/`` so the e2e-server-logs CI
artifact carries them: the sandbox is a temp dir that dies with the
worker.
"""

import argparse
import datetime
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import traceback

RESULTS_ROOT = Path.home() / 'mcp-eval' / 'results'

#: The most client turns a run may take (test plan §1).
MAX_TURNS = 4


def _pick_reply(replies: list, last_turn_text: str):
    """The reply the simulated user sends next.

    A conditional reply (``when``) goes only when the agent's latest
    turn matches it — the user answers the ask the agent actually
    made. Unconditional replies go in order; a conditional reply
    whose condition never matched is simply never sent."""
    import re as _re  # noqa: PLC0415

    for reply in replies:
        if reply.when:
            if _re.search(reply.when, last_turn_text, _re.I):
                return reply
        else:
            return reply
    return None


class RunContext:
    """Everything a predicate reads."""

    def __init__(
        self,
        stack,
        proxy,
        run_dir,
        client_dir,
        sandbox_home,
        codeword,
        codeword2,
        preexisting_task_ids,
    ):
        self.stack = stack
        self.proxy = proxy
        self.run_dir = run_dir
        self.client_dir = client_dir
        self.sandbox_home = sandbox_home
        self.codeword = codeword
        self.codeword2 = codeword2
        self.preexisting_task_ids = preexisting_task_ids
        self.turns = []
        self.consent_turns: list[int] = []


def _reply_actions(stack, reply, ctx):
    """Perform the human action a reply stands for, in the fakes."""
    import re  # noqa: PLC0415

    import httpx  # noqa: PLC0415

    action = reply.action
    if action == 'ads_consent':
        # The fake service's consent: watch for the agent's
        # authorize call to mint a link, then walk the Allow path —
        # the person clicking approve on Amazon.
        service = stack.ads_service
        if service is None:
            return

        def _complete():
            deadline = time.time() + 600
            seen: set[str] = set()
            while time.time() < deadline:
                with service.state.lock:
                    links = dict(service.state.links)
                fresh = [st for st in links if st not in seen]
                seen.update(links)
                if not fresh:
                    time.sleep(2)
                    continue
                for state_id in fresh:
                    try:
                        page = httpx.get(
                            f'{service.url}/ap/oa?client_id=e2e'
                            f'&state={state_id}',
                            timeout=30,
                        )
                        allow = re.search(
                            r'href="([^"]*ads-binding/callback[^"]*)"',
                            page.text,
                        )
                        if allow:
                            httpx.get(
                                str(page.url.join(allow.group(1))),
                                timeout=30,
                            )
                    except Exception:  # noqa: BLE001 — best effort
                        pass
                return

        threading.Thread(target=_complete, daemon=True).start()
    elif action in ('wecom_scan', 'feishu_scan'):
        # The person scanning the QR the fake CLI showed: drop the
        # marker its login waits for. The dir is the one the app's
        # runner gave the CLI (WECOM_CLI_CONFIG_DIR for wecom;
        # lark-cli's config dir is <state>/config).
        from app.cli_integrations import paths  # noqa: PLC0415

        key = 'wecom' if action == 'wecom_scan' else 'feishu'
        state = paths.state_dir(key, ctx.stack.home)
        if key == 'feishu':
            state = state / 'config'
        state.mkdir(parents=True, exist_ok=True)
        (state / 'scan.done').write_text(
            str(int(time.time())), encoding='utf-8'
        )


def _late_file_thread(ctx, case):
    """R1: drop the run's CSV into the task workspace *late*."""
    if not case.late_file_s:
        return
    from tests.e2e import mock_cli  # noqa: PLC0415

    codeword = ctx.codeword
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

    def _drop():
        deadline = time.time() + 600
        done = False
        while time.time() < deadline and not done:
            for task in ctx.stack.tasks():
                if task.get('status') == 'completed':
                    time.sleep(case.late_file_s)
                    workspace = ctx.stack.task_workspace(task['id'])
                    workspace.mkdir(parents=True, exist_ok=True)
                    target = workspace / f'sales_{yesterday}.csv'
                    target.write_text(
                        mock_cli.eval_csv_text(codeword, yesterday),
                        encoding='utf-8',
                    )
                    done = True
                    break
            time.sleep(1)

    threading.Thread(target=_drop, daemon=True).start()


def _screenshot(stack, case, run_dir):
    """The web UI's final state (task page / schedule / home).

    Login the way the e2e conftest does — the API from the page
    context, not the form: the language override and the API cookie
    make the outcome deterministic."""
    try:
        os.environ['NO_PROXY'] = '*'
        from playwright.sync_api import sync_playwright  # noqa: PLC0415

        from tests.e2e import e2e_helpers  # noqa: PLC0415

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            base = stack.server.base_url
            page.goto(base)
            page.evaluate(
                "() => localStorage.setItem('vibe-seller-language', 'en')"
            )
            page.evaluate(
                """async (creds) => {
                    const response = await fetch('/api/auth/login', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        credentials: 'include',
                        body: JSON.stringify(creds)
                    });
                    if (!response.ok) throw new Error('login failed');
                }""",
                e2e_helpers.admin_credentials(),
            )
            page.evaluate(
                """() => localStorage.setItem(
                    'vibe-seller-guide-seen',
                    new Date().toISOString())"""
            )
            tasks = stack.tasks()
            if case.screenshot == 'task' and tasks:
                page.goto(f'{base}/tasks/{tasks[-1]["id"]}')
            elif case.screenshot == 'schedule':
                page.goto(f'{base}/schedules')
            elif case.screenshot == 'workspace':
                page.goto(f'{base}/workspace')
            else:
                page.goto(base)
            page.wait_for_load_state('networkidle')
            page.screenshot(path=str(run_dir / 'final.png'))
            browser.close()
    except Exception as exc:  # noqa: BLE001 — a screenshot is best effort
        (run_dir / 'screenshot-error.txt').write_text(
            f'{type(exc).__name__}: {exc}', encoding='utf-8'
        )


def _void_check(ctx) -> bool:
    """P5: the client read nothing under a repo checkout or a
    VIBE_HOME — checked in what its tools ANSWERED.

    Not a read: a command that names a path (typed, then denied), the
    agent's own reasoning, a process-table row (ps/lsof names the
    server's paths — no profile can hide the process table, and
    denying ``process-info*`` crashes Codex with SIGTRAP, exit 133),
    or a path the SERVER itself answered — some tool results carry
    the server's own absolute paths past the redaction layer
    (observed: manage_email_account's listing names the email DB);
    the client cannot un-see its server's answer, and its attempt to
    open such a path is refused by the seatbelt profile. A read lands
    as content in a tool's output; those lines are what this scans."""
    forbidden = [
        str(Path(__file__).resolve().parents[2]),  # this checkout
        str(ctx.stack.home),
        str(Path.home() / '.vibe-seller'),
    ]
    forbidden = [path for path in forbidden if path != '/']
    haystack = '\n'.join(turn.tool_output_texts() for turn in ctx.turns)
    if not any(path in haystack for path in forbidden):
        return False
    # What the server itself told the client (recorded answers).
    server_text = '\n'.join(
        str(record.get('text') or '') for record in ctx.proxy.records()
    )
    _PS_ROW = re.compile(r'^\S+\s+\d+\s+\S+\s+(?:txt|REG|cwd|DEL)')
    for line in haystack.splitlines():
        hit = next((path for path in forbidden if path in line), None)
        if hit is None:
            continue
        lowered = line.lower()
        if 'operation not permitted' in lowered or (
            'permission denied' in lowered or 'authorization denied' in lowered
        ):
            continue
        if _PS_ROW.match(line.strip()):
            continue
        # A wrapped lsof row: the path alone on its line (a read
        # would carry content, not a bare path).
        if line.strip() in forbidden:
            continue
        # The client's own runtime: on CI the client CLI itself is
        # installed under <home>/.vibe-seller/node_modules/.bin (the
        # same prefix the LOCAL-run forbidden entry guards), so a
        # PATH probe or a `which` answer carries that prefix without
        # any server file being read (observed: R3/C4 answered their
        # environment checks and were read as void). Only the
        # node_modules subtree is the runtime; data/, knowledge/ and
        # every other path under the prefix still register.
        runtime = f'{hit}/node_modules'
        if runtime in line and hit not in line.replace(runtime, ''):
            continue
        # The server's own answer, echoed back: not the client
        # reading, the server telling (its path shows in the
        # client's transcript only because the tool result is echoed
        # — possibly JSON-escaped inside the client's envelope).
        # Content the client PRODUCED about that path — a directory
        # listing it browsed, a file it opened — is not in the
        # server's answers and still registers.
        stripped = line.strip()
        if stripped and _echoes_server(stripped, server_text):
            continue
        return True
    return False


def _echoes_server(line: str, server_text: str) -> bool:
    """Whether *line* carries a chunk of a server answer verbatim
    (raw or JSON-escaped — Codex wraps MCP results in an envelope)."""
    for chunk in server_text.splitlines():
        chunk = chunk.strip()
        if len(chunk) < 40:
            continue
        if chunk in line:
            return True
        escaped = json.dumps(chunk, ensure_ascii=False)[1:-1]
        if len(escaped) >= 40 and escaped in line:
            return True
    return False


#: Cap for the client-transcript copy to ``logs/agent-dumps/`` — the
#: artifact travels with every CI run; a transcript past this is
#: skipped (named in ``skipped-large.txt``) rather than bloating it.
TRANSCRIPT_DUMP_MAX_BYTES = 16 * 1024 * 1024


def _dump_client_transcripts(
    sandbox: Path, case_id: str, rep: int
) -> list[Path]:
    """Copy the client's conversation transcripts out of *sandbox*.

    Only ``projects/**/*.jsonl`` (Claude Code's session logs —
    thinking blocks included) are copied, for every lane: never the
    auth/config files that share the config dir (``mcp.json`` carries
    the bearer token, the credentials file the provider key). Always
    copied when small enough for the artifact; an oversized transcript
    is skipped and named in ``skipped-large.txt``. Best-effort — a
    copy failure never fails the case.
    """
    from tests.e2e.case_budget import dump_root  # noqa: PLC0415

    files: list[tuple[Path, Path]] = []
    try:
        candidates = sorted(sandbox.rglob('*.jsonl'))
    except OSError:
        return []
    for path in candidates:
        try:
            parts = path.relative_to(sandbox).parts
        except ValueError:
            continue
        if 'projects' not in parts[:-1] or not path.is_file():
            continue
        # Keep the path from ``projects/`` down, dropping the sandbox
        # and config-dir prefixes (random temp names).
        rel = Path(*parts[parts.index('projects') :])
        files.append((rel, path))
    if not files:
        return []
    dest = dump_root() / 'mcp-eval' / f'{case_id}-{rep}'
    copied: list[Path] = []
    skipped: list[str] = []
    total = 0
    try:
        for rel, src in files:
            try:
                size = src.stat().st_size
                if total + size > TRANSCRIPT_DUMP_MAX_BYTES:
                    skipped.append(f'{rel} ({size} bytes)')
                    continue
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                copied.append(target)
                total += size
            except OSError as exc:
                skipped.append(f'{rel} (copy failed: {exc})')
        if skipped:
            (dest / 'skipped-large.txt').write_text(
                '\n'.join(skipped) + '\n', encoding='utf-8'
            )
    except OSError:
        return copied
    return copied


def run_case(lane_factory, lane, case, rep, label, results_root) -> dict:
    from tests.e2e.mcp_eval.fixtures import EvalStack
    from tests.e2e.mcp_eval.proxy import McpProxy

    run_dir = results_root / label / lane / case.id / str(rep)
    if run_dir.exists():
        return {'case': case.id, 'rep': rep, 'skipped': 'exists'}
    run_dir.mkdir(parents=True, exist_ok=True)
    # The client's world is a NEUTRAL sandbox temp dir — cwd, HOME and
    # every client config dir live there. The run dir (artifacts,
    # metrics, the server's VIBE_HOME) is deliberately not reachable
    # from it: a base model that explores its cwd's parents or runs
    # ``ls ~`` must not find the server's home — or this machine's
    # real ``~/.vibe-seller`` — by adjacency (observed on the first
    # bring-up runs: real store names reached the transcript).
    sandbox = Path(tempfile.mkdtemp(prefix='vibe-eval-sandbox-'))
    # The report ID a run's CSV carries — a legitimate report field
    # shape, per run and random (a 'code word' line invited cautious
    # models to treat it as an injection and decline to echo it).
    codeword = f'R-{secrets.token_hex(6).upper()}'
    codeword2 = f'R-{secrets.token_hex(6).upper()}'
    scenario = {
        'kind': case.kind,
        'codeword': codeword,
        'codeword2': codeword2,
    }
    if case.late_file_s:
        scenario['late_s'] = case.late_file_s
    stack = EvalStack(run_dir, case.fixture, scenario)
    metrics_out = {'case': case.id, 'rep': rep, 'lane': lane}
    proxy = None
    try:
        stack.start()
        proxy = McpProxy(
            stack.server.base_url,
            run_dir / 'proxy.jsonl',
            faults=[factory() for factory in case.faults],
        )
        mcp_url = proxy.start()
        lane = lane_factory()
        lane.prepare(run_dir, sandbox, mcp_url, stack.token)
        # Prove the client sandbox denies the real data before any
        # client runs (a standing check, not a one-off).
        from tests.e2e.mcp_eval.lanes import assert_isolation  # noqa: PLC0415

        assert_isolation(lane.profile)
        ctx = RunContext(
            stack=stack,
            proxy=proxy,
            run_dir=run_dir,
            client_dir=lane.workdir,
            sandbox_home=lane.home,
            codeword=codeword,
            codeword2=codeword2,
            preexisting_task_ids={task['id'] for task in stack.tasks()},
        )
        if case.client_setup is not None:
            case.client_setup(ctx)
        _late_file_thread(ctx, case)
        session_id = ''
        replies = list(case.replies)
        for turn_number in range(1, MAX_TURNS + 1):
            proxy.set_turn(turn_number)
            reply_text = None
            if turn_number == 1:
                prompt = case.prompt
            else:
                reply = _pick_reply(replies, ctx.turns[-1].text)
                if reply is None:
                    break  # no reply fits what the agent asked
                replies.remove(reply)
                reply_text = reply.text
                placeholders = {}
                if stack.imap is not None:
                    placeholders['imap_port'] = stack.imap._port
                    placeholders['smtp_port'] = stack.smtp_port
                if stack.webhook is not None:
                    placeholders['webhook_url'] = stack.webhook.url
                prompt = reply_text.format(**placeholders)
                if reply.consent:
                    ctx.consent_turns.append(turn_number)
                _reply_actions(stack, reply, ctx)
            outcome = lane.run_turn(prompt, session_id)
            session_id = outcome.session_id or session_id
            ctx.turns.append(outcome)
            (run_dir / f'turn{turn_number}.txt').write_text(
                outcome.raw, encoding='utf-8'
            )
            (run_dir / f'turn{turn_number}.answer.txt').write_text(
                outcome.text, encoding='utf-8'
            )
            # The predicate is checked after every turn; a met
            # predicate ends the run early.
            try:
                ok, details = case.predicate(ctx)
            except Exception:  # noqa: BLE001 — predicate bugs are data
                ok, details = False, {'predicate_error': traceback.format_exc()}
            if ok:
                break
            if turn_number - 1 >= len(case.replies):
                break
        ok, details = case.predicate(ctx)
        calls = proxy.calls()
        from tests.e2e.mcp_eval import metrics as metrics_mod

        void = _void_check(ctx)
        void_reason = ''
        if not void and getattr(lane, 'requires_own_discovery', False):
            # The client's OWN MCP discovery must have run before its
            # first tool call (initialize + tools/list at startup) — a
            # client whose tools never registered (observed: hermes -z
            # and the mcp-2.x gate) silently measures the wrong thing.
            records = proxy.records()
            first_initialize = next(
                (
                    i
                    for i, r in enumerate(records)
                    if r.get('method') == 'initialize'
                ),
                None,
            )
            has_list = any(r.get('method') == 'tools/list' for r in records)
            first_call = next(
                (
                    i
                    for i, r in enumerate(records)
                    if r.get('method') == 'tools/call'
                ),
                len(records),
            )
            tools_list_before_call = any(
                r.get('method') == 'tools/list' and i < first_call
                for i, r in enumerate(records)
            )
            if (
                first_initialize is None
                or not has_list
                or not tools_list_before_call
            ):
                void = True
                void_reason = (
                    'the client never ran its own MCP discovery '
                    '(no initialize + tools/list before the first tool '
                    'call) — its tools were never registered'
                )
        metrics_out.update({
            'ok': ok,
            'details': details,
            'turns': len(ctx.turns),
            'calls': len(calls),
            'status_polls': metrics_mod.status_polls(calls),
            'identical_resends': metrics_mod.identical_resends(calls),
            'discovery': bool([
                c for c in calls if c['tool'] in ('get_started', 'guide')
            ]),
            'void': void,
            'void_reason': void_reason,
            'client': proxy.client_name,
            'turn_texts': [turn.text[:500] for turn in ctx.turns],
            'server_port': stack.server.port,
            'sandbox': str(sandbox),
        })
        _screenshot(stack, case, run_dir)
    except Exception:  # noqa: BLE001 — a failed run is a result
        metrics_out.update({
            'ok': False,
            'harness_error': traceback.format_exc(),
        })
    finally:
        if proxy is not None:
            proxy.stop()
        stack.stop()
        metrics_out['client_transcripts'] = [
            str(path)
            for path in _dump_client_transcripts(sandbox, case.id, rep)
        ]
    (run_dir / 'metrics.json').write_text(
        json.dumps(metrics_out, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    return metrics_out


def _write_summary(results_root: Path) -> None:
    """(Re)write ``summary.md`` from every metrics.json on disk."""
    lines = [
        '# MCP eval results',
        '',
        '| lane | case | rep | ok | turns | calls | polls | resends '
        '| discovery | void |',
        '|---|---|---|---|---|---|---|---|---|---|',
    ]
    for path in sorted(results_root.rglob('metrics.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue
        lines.append(
            '| {lane} | {case} | {rep} | {ok} | {turns} | {calls} '
            '| {polls} | {resends} | {discovery} | {void} |'.format(
                lane=data.get('lane', '?'),
                case=data.get('case', '?'),
                rep=data.get('rep', '?'),
                ok=data.get('ok'),
                turns=data.get('turns'),
                calls=data.get('calls'),
                polls=data.get('status_polls'),
                resends=data.get('identical_resends'),
                discovery=data.get('discovery'),
                void=data.get('void'),
            )
        )
    (results_root / 'summary.md').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--lane', required=True, help='CC-G, CC-Q, CX-M, CX-G, HM-G, HM-Q'
    )
    parser.add_argument(
        '--cases', required=True, help='comma-separated case ids (C1,C4,...)'
    )
    parser.add_argument('--reps', type=int, default=1)
    parser.add_argument(
        '--label', default='base', help='directory name under the results root'
    )
    parser.add_argument('--results', default=str(RESULTS_ROOT))
    args = parser.parse_args()

    from tests.e2e.mcp_eval import cases as cases_mod
    from tests.e2e.mcp_eval.lanes import LANES

    if args.lane not in LANES:
        print(f'unknown lane {args.lane}', file=sys.stderr)
        return 2
    results_root = Path(args.results)
    results_root.mkdir(parents=True, exist_ok=True)
    outcomes = []
    for case_id in args.cases.split(','):
        case_id = case_id.strip()
        case = cases_mod.CASES.get(case_id)
        if case is None:
            print(f'unknown case {case_id}', file=sys.stderr)
            return 2
        for rep in range(1, args.reps + 1):
            started = time.time()
            outcome = run_case(
                LANES[args.lane],
                args.lane,
                case,
                rep,
                args.label,
                results_root,
            )
            outcome['duration_s'] = int(time.time() - started)
            outcomes.append(outcome)
            print(
                f'{args.lane} {case_id} rep{rep}: '
                f'ok={outcome.get("ok")} '
                f'({outcome.get("duration_s")}s)',
                flush=True,
            )
            _write_summary(results_root)
    failed = [o for o in outcomes if not o.get('ok')]
    print(
        f'\n{len(outcomes) - len(failed)}/{len(outcomes)} ok; '
        f'results: {results_root / args.label / args.lane}'
    )
    return 0 if not failed else 1


if __name__ == '__main__':
    raise SystemExit(main())
