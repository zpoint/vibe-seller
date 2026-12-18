"""Workflow tests for the MCP error contract (E1–E5 of the redesign
test plan, ``~/briefs/mcp-redesign-test-plan.md`` § 4a).

Real HTTP → the real dispatcher → the real routes; what these pin:

* **E1** the retired-argument grace path: ``messages_limit`` (served
  until v0.4.3, removed in #414) is dropped with a note, not refused
  — five installs still send it from cached schemas;
* **E2** the loop brake: the observed Hermes storm (1,289 identical
  failing ``wait_task`` calls in four minutes) is contained — from
  the 6th identical failing call on, ``loop_stopped`` answers without
  running the handler;
* **E3** no dead ends: every tool × {missing required, wrong type,
  unknown arg, unknown id, wrong state} answers the error contract —
  a code from the enum, ``recoverable`` derived from it, and a
  next_step that is a REAL, schema-valid call DIFFERENT from the
  failing one (or a guide topic when no concrete call exists);
* **E4** task outputs: a completed task that produced files points at
  them (``task_files`` first in next_actions, ``files_count`` in
  get_task), and files that are not there yet answer ``not_ready``
  with the wait that ends when they can exist;
* **E5** the telemetry the study was blind without: unknown tool
  names (prefixed spellings by the tool they name, formerly-served
  names by name, everything else ``unknown``), unknown argument keys
  from the fixed historical vocabulary, and a session id.
"""

import json
import sys
import uuid

import pytest

import app.agent_mcp.errors  # noqa: F401 — loads the submodule
from app.agent_mcp.registry import TOOLS, find_tool
import app.agent_mcp.router  # noqa: F401 — loads the submodule
from app.agent_mcp.support import RECOVERABLE_CODES, ErrorCode
import app.agent_mcp.tools_workspace as tools_workspace_mod
from app.telemetry_mcp import flush_mcp_usage
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.test_wf_agent_mcp import call_tool, make_store, rpc

pytestmark = pytest.mark.workflow

# The package's ``router`` attribute is the APIRouter; the MODULES are
# what hold the dispatcher and the error machinery under test (the
# same alias trick as test_mcp_router_guards).
router_mod = sys.modules['app.agent_mcp.router']
errors_mod = sys.modules['app.agent_mcp.errors']

MCP_PATH = '/api/mcp'
_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'

VALID_CODES = {code.value for code in ErrorCode}
RECOVERABLE_VALUES = {code.value for code in RECOVERABLE_CODES}


def _capture(monkeypatch):
    """Capture telemetry.send the way test_wf_mcp_telemetry does."""
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        'app.telemetry.send',
        lambda event, props=None: events.append((event, dict(props or {}))),
    )
    flush_mcp_usage()
    events.clear()
    return events


async def _completed_task(client, title='Error Contract Store') -> str:
    store_id = await make_store(client, title)
    created = await client.post(
        '/api/tasks', json={'title': 'Probe', 'store_id': store_id}
    )
    task_id = created.json()['id']
    await wait_for_task(client, task_id)
    return task_id


async def _completed_task_with_files(client, files: dict) -> str:
    task_id = await _completed_task(client)
    task_dir = _TASKS_DIR / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        (task_dir / name).write_bytes(
            payload if isinstance(payload, bytes) else payload.encode()
        )
    return task_id


def error_payload(envelope) -> dict:
    """The parsed error contract of an isError result.

    The one text content is the JSON object, and structuredContent
    carries the same object — both are the contract.
    """
    assert envelope['isError'] is True, envelope
    payload = json.loads(envelope['content'][0]['text'])
    assert envelope['structuredContent'] == payload, envelope
    return payload


def _conforms(spec: dict, value) -> bool:
    """Whether *value* satisfies one property spec (type + enum)."""
    if value is None:
        return True
    declared = spec.get('type')
    allowed = {declared} if isinstance(declared, str) else set(declared or ())
    if not allowed:
        return True
    # The type ladder the dispatcher itself uses.
    if isinstance(value, bool):
        name = 'boolean'
    elif isinstance(value, int):
        name = 'integer'
    elif isinstance(value, float):
        name = 'number'
    elif isinstance(value, str):
        name = 'string'
    elif isinstance(value, list):
        name = 'array'
    elif isinstance(value, dict):
        name = 'object'
    else:
        return False
    if name not in allowed:
        # A number sent as text is coerced by the dispatcher, so it
        # conforms; other crosses do not.
        return name == 'string' and (
            'integer' in allowed or 'number' in allowed or 'boolean' in allowed
        )
    enum = spec.get('enum')
    return enum is None or value in enum


def assert_contract(payload: dict, sent_tool: str, sent_args: dict) -> None:
    """The error contract, held on EVERY error a walker case yields.

    * ``code`` is from the fixed enum and ``recoverable`` is derived
      from it (never an independent claim);
    * a ``next_step`` or a ``guide`` is present — no error is a dead
      end;
    * a next_step names a SERVED tool, its args conform to that
      tool's schema, and it is never the identical failing call (the
      storm shape the loop brake exists for).
    """
    assert payload['code'] in VALID_CODES, payload
    assert isinstance(payload['message'], str) and payload['message'], payload
    assert payload['recoverable'] == (payload['code'] in RECOVERABLE_VALUES), (
        payload
    )
    step = payload.get('next_step')
    guide = payload.get('guide')
    assert step is not None or guide is not None, payload
    if step is not None:
        assert isinstance(step, dict), payload
        if 'ask_user' in step:
            assert isinstance(step['ask_user'], str) and step['ask_user']
            return
        target = find_tool(step['tool'])
        assert target is not None, payload
        args = step['args']
        assert isinstance(args, dict), payload
        properties = target.input_schema.get('properties', {})
        for name, value in args.items():
            assert name in properties, (name, payload)
            assert _conforms(properties[name], value), (name, value, payload)
        assert (
            step['tool'],
            json.dumps(args, sort_keys=True, default=str),
        ) != (
            sent_tool,
            json.dumps(sent_args, sort_keys=True, default=str),
        ), payload


async def _call_raw(client, name: str, arguments: dict):
    """One tools/call; returns the raw result envelope."""
    response = await rpc(
        client, 'tools/call', {'name': name, 'arguments': arguments}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert 'error' not in body, body
    return body['result']


# ── E1: the retired-argument grace path ──────────────────────


class TestRetiredArgumentGrace:
    async def test_messages_limit_is_dropped_with_a_note(
        self, admin_client, install_fake_agent
    ):
        """The #414 regression: clients on cached schemas still send
        ``messages_limit``; the grace path answers success plus a
        note naming the replacement, never unknown_arg."""
        task_id = await _completed_task(admin_client)
        result, envelope = await call_tool(
            admin_client,
            'get_task_log',
            {'task_id': task_id, 'messages_limit': 30},
        )
        assert envelope['isError'] is False, result
        assert result['task_id'] == task_id
        assert any(
            'messages_limit' in note and 'limit' in note
            for note in result.get('notes', [])
        ), result

    def test_browser_force_is_dropped_with_a_note(self):
        """The other argument git history removed (``force``, #286):
        the same grace path — dropped with its note, never refused."""
        args, notes = errors_mod._normalise_arguments(
            find_tool('browser'), {'action': 'start_web', 'force': True}
        )
        assert 'force' not in args
        assert any('force' in note for note in notes), notes

    def test_a_retired_arg_alongside_an_unknown_one_is_refused(
        self,
    ):
        """A retired key does not smuggle a genuinely unknown one
        past the refusal — only the retired key is forgiven."""
        with pytest.raises(errors_mod.ArgumentRejected) as exc_info:
            errors_mod._normalise_arguments(
                find_tool('get_task_log'),
                {'task_id': 'x', 'messages_limit': 5, 'zzz_bogus': 1},
            )
        assert 'zzz_bogus' in str(exc_info.value)
        assert 'messages_limit' not in str(exc_info.value)


# ── E2: the loop brake ────────────────────────────────────────


class TestLoopBrake:
    async def test_the_unknown_argument_storm_is_contained(
        self, admin_client, monkeypatch
    ):
        """The literal Hermes replay: wait_task with an unknown
        argument, 50 identical calls. Calls 1..5 answer the real
        rejection (bad_arguments); from the 6th on, loop_stopped with
        a retry hint."""
        # A wider window keeps the run deterministic: the brake is a
        # rate rule, and the assertion is about the COUNT, not the
        # wall-clock the 50 ASGI round trips happen to take.
        monkeypatch.setattr(errors_mod, 'LOOP_BRAKE_WINDOW_SECONDS', 60.0)
        events = _capture(monkeypatch)
        arguments = {
            'task_id': f'zzz-storm-{uuid.uuid4().hex[:8]}',
            'zzz_storm_arg': 1,
        }
        codes = []
        for _ in range(50):
            envelope = await _call_raw(admin_client, 'wait_task', arguments)
            codes.append(error_payload(envelope)['code'])
        assert codes[:5] == ['bad_arguments'] * 5, codes
        assert set(codes[5:]) == {'loop_stopped'}, codes
        stopped = error_payload(
            await _call_raw(admin_client, 'wait_task', arguments)
        )
        assert stopped['retry_after_s'] == errors_mod.LOOP_BRAKE_RETRY_AFTER_S
        assert stopped['recoverable'] is False
        flush_mcp_usage()
        storms = [
            props
            for event, props in events
            if event == 'mcp_tool_called'
            and props.get('error_category') == 'loop_stopped'
        ]
        assert sum(p['calls'] for p in storms) == 46, storms

    async def test_the_handler_stops_running_past_the_limit(
        self, admin_client, monkeypatch
    ):
        """A failing call that reaches the HANDLER (unknown task id):
        the handler runs for the first five identical calls and not
        once after — counted with a spy around the registered one."""
        monkeypatch.setattr(errors_mod, 'LOOP_BRAKE_WINDOW_SECONDS', 60.0)
        definition = find_tool('wait_task')
        real = definition.handler
        runs = []

        async def spy(ctx, args):
            runs.append(args['task_id'])
            return await real(ctx, args)

        monkeypatch.setattr(definition, 'handler', spy)
        arguments = {'task_id': f'zzz-gone-{uuid.uuid4().hex[:8]}'}
        codes = []
        for _ in range(12):
            envelope = await _call_raw(admin_client, 'wait_task', arguments)
            codes.append(error_payload(envelope)['code'])
        assert codes[:5] == ['not_found'] * 5, codes
        assert set(codes[5:]) == {'loop_stopped'}, codes
        assert len(runs) == errors_mod.LOOP_BRAKE_MAX_FAILURES, runs

    async def test_a_success_clears_the_brake(self, admin_client):
        """The brake counts failures of a call that keeps failing —
        a success in between resets it. read_knowledge on a path
        that does not exist yet fails not_found; once the file is
        there the call succeeds, and later failures start from zero
        instead of piling onto the cleared count."""
        root = tools_workspace_mod.workspace_manager.root
        monkeypatch_window = errors_mod.LOOP_BRAKE_WINDOW_SECONDS
        errors_mod.LOOP_BRAKE_WINDOW_SECONDS = 60.0
        (root / 'knowledge').mkdir(parents=True, exist_ok=True)
        rel = f'knowledge/zzz-clear-{uuid.uuid4().hex[:6]}.md'
        target = root / rel
        try:
            arguments = {'path': rel}
            for _ in range(4):
                envelope = await _call_raw(
                    admin_client, 'read_knowledge', arguments
                )
                assert error_payload(envelope)['code'] == 'not_found'
            target.write_text('now here', encoding='utf-8')
            ok, envelope = await call_tool(
                admin_client, 'read_knowledge', arguments
            )
            assert envelope['isError'] is False, ok
            target.unlink()
            # Two more failures after the success: without the clear
            # these would be failures 5 and 6 — the second refused.
            codes = []
            for _ in range(2):
                envelope = await _call_raw(
                    admin_client, 'read_knowledge', arguments
                )
                codes.append(error_payload(envelope)['code'])
            assert codes == ['not_found', 'not_found'], codes
        finally:
            errors_mod.LOOP_BRAKE_WINDOW_SECONDS = monkeypatch_window
            target.unlink(missing_ok=True)


# ── E3: no dead ends ──────────────────────────────────────────


def _walker_cases(definition, base: dict) -> list[tuple[str, dict]]:
    """The broken calls the walker drives for one tool.

    Every case is either refused by the dispatcher's normaliser
    (missing required, wrong type, unknown arg) or reaches the
    handler with an id nothing owns (unknown id) — so the walker
    never performs a successful write.
    """
    cases: list[tuple[str, dict]] = []
    schema = definition.input_schema
    properties = schema.get('properties', {})
    required = schema.get('required', [])
    if required:
        dropped = dict(base)
        dropped.pop(required[0], None)
        cases.append((f'missing {required[0]}', dropped))
    # A wrong type for the first property that declares one: an
    # integer where a string is expected, or text where a number is
    # (and text that PARSES as a number is coerced, so 'not a number'
    # is the shape that must be refused).
    for name, spec in properties.items():
        declared = spec.get('type')
        allowed = (
            {declared} if isinstance(declared, str) else set(declared or ())
        )
        wrong = dict(base)
        if 'string' in allowed:
            wrong[name] = 12345
        elif 'integer' in allowed or 'number' in allowed:
            wrong[name] = 'not-a-number'
        else:
            continue
        cases.append((f'wrong type {name}', wrong))
        break
    unknown = dict(base)
    unknown['zzz_walker_probe'] = 1
    cases.append(('unknown arg', unknown))
    # An id nothing owns, where the tool takes one.
    for key in (
        'task_id',
        'store_id',
        'schedule_id',
        'slug',
        'bot_id',
        'account_id',
        'profile_id',
    ):
        if key in base and base[key]:
            gone = dict(base)
            gone[key] = f'zzz-gone-{uuid.uuid4().hex[:8]}'
            cases.append((f'unknown {key}', gone))
            break
    return cases


# A valid-looking substrate per tool. The walker only ever sends a
# BROKEN variant of these (see _walker_cases); the base itself is
# never executed.
def _base_calls(task_id: str, store_id: str) -> dict:
    return {
        'ads_api': {'action': 'status'},
        'answer_question': {'task_id': task_id, 'answers': {'q?': 'a'}},
        'app_settings': {'action': 'get'},
        'browser': {'action': 'start_store', 'store_id': store_id},
        'create_schedule': {'title': 'Walker probe', 'schedule_type': 'daily'},
        'create_task': {'description': 'walker probe', 'store_id': store_id},
        'delete_schedule': {'schedule_id': 'zzz-none'},
        'delete_task': {'task_id': task_id},
        'get_attention': {},
        'get_pending_questions': {'task_id': task_id},
        'get_started': {},
        'get_task': {'task_id': task_id},
        'get_task_log': {'task_id': task_id},
        'guide': {},
        'image_request': {'task_id': task_id, 'action': 'get'},
        'integration': {'action': 'status'},
        'list_schedules': {},
        'list_stores': {},
        'list_tasks': {'limit': 5},
        'manage_chat_bot': {'action': 'get', 'bot_id': 'zzz-none'},
        'manage_email_account': {'action': 'get', 'account_id': 'zzz-none'},
        'manage_profile': {'action': 'get', 'profile_id': 'zzz-none'},
        'manage_skill': {'action': 'get', 'slug': 'zzz-none'},
        'manage_store': {'action': 'get', 'store_id': store_id},
        'manage_ticktick': {'action': 'status'},
        'manage_ziniao_account': {
            'action': 'update',
            'account_id': 'zzz-none',
            'name': 'renamed',
        },
        'read_knowledge': {'path': 'knowledge/zzz-walker-missing.md'},
        'retry_task': {'task_id': task_id},
        'review_plan': {'task_id': task_id, 'approve': True},
        'review_schedule_plan': {
            'schedule_id': 'zzz-none',
            'approve': True,
        },
        'run_schedule': {'schedule_id': 'zzz-none'},
        'send_message': {'task_id': task_id, 'message': 'walker probe'},
        'stop_task': {'task_id': task_id},
        'task_files': {'task_id': task_id, 'action': 'list'},
        'update_schedule': {'schedule_id': 'zzz-none', 'paused': True},
        'upload_file': {
            'filename': 'probe.txt',
            'mime_type': 'text/plain',
            'size': 5,
        },
        'wait_task': {'task_id': task_id, 'timeout_seconds': 1},
        'workspace_assistant': {'action': 'status'},
        'workspace_file': {'action': 'tree'},
    }


class TestNoDeadEnds:
    async def test_every_tools_error_answers_the_contract(
        self, admin_client, install_fake_agent
    ):
        """Every tool × every walker case: the isError result parses,
        the code is from the enum, recoverable is derived from it,
        and the next step is a served, schema-valid, DIFFERENT call
        (or a guide topic / ask_user when no call exists)."""
        task_id = await _completed_task(admin_client)
        store_id = (await call_tool(admin_client, 'list_stores', {}))[0][
            'stores'
        ][0]['id']
        bases = _base_calls(task_id, store_id)
        assert {definition.name for definition in TOOLS} == set(bases), (
            'the walker must cover every served tool'
        )
        walked = 0
        for definition in sorted(TOOLS, key=lambda d: d.name):
            for label, arguments in _walker_cases(
                definition, bases[definition.name]
            ):
                envelope = await _call_raw(
                    admin_client, definition.name, arguments
                )
                assert envelope['isError'] is True, (
                    definition.name,
                    label,
                    envelope,
                )
                payload = error_payload(envelope)
                assert_contract(payload, definition.name, arguments)
                walked += 1
        assert walked >= 100, walked

    async def test_wrong_state_errors_answer_the_contract(
        self, admin_client, install_fake_agent
    ):
        """The state-shaped failures: answering a question nobody
        asked, confirming an image card that is not there, reviewing
        a plan that is not waiting, reading a path nothing owns.
        Each answers the contract, and the state ones are conflicts
        whose next step re-reads the state."""
        task_id = await _completed_task(admin_client)
        cases = [
            (
                'answer_question',
                {'task_id': task_id, 'answers': {'q?': 'a'}},
            ),
            (
                'image_request',
                {'task_id': task_id, 'action': 'confirm'},
            ),
            (
                'review_plan',
                {'task_id': task_id, 'approve': True},
            ),
            (
                'read_knowledge',
                {'path': 'knowledge/zzz-walker-missing.md'},
            ),
            (
                'workspace_file',
                {'action': 'read', 'path': 'knowledge/zzz-walker-missing.md'},
            ),
        ]
        for tool, arguments in cases:
            envelope = await _call_raw(admin_client, tool, arguments)
            assert envelope['isError'] is True, (tool, envelope)
            payload = error_payload(envelope)
            assert_contract(payload, tool, arguments)
            if tool in ('answer_question', 'image_request'):
                assert payload['code'] == 'conflict', payload


# ── E4: task outputs ──────────────────────────────────────────


class TestTaskOutputs:
    async def test_completed_task_with_files_points_at_them(
        self, admin_client, install_fake_agent
    ):
        task_id = await _completed_task_with_files(
            admin_client, {'report.csv': 'a,b\n1,2\n'}
        )
        try:
            detail, envelope = await call_tool(
                admin_client, 'get_task', {'task_id': task_id}
            )
            assert envelope['isError'] is False, detail
            assert detail['files_count'] >= 1, detail
            assert detail['next_actions'][0] == 'task_files', detail

            listed, envelope = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            assert envelope['isError'] is False, listed
            assert 'report.csv' in [f['name'] for f in listed['files']]
        finally:
            await _delete_task(admin_client, task_id)

    async def test_files_that_are_not_there_yet_are_not_ready(
        self, admin_client
    ):
        """A task that has not run yet (defer_start, no dispatcher
        under test) has no workspace: task_files answers not_ready
        with the wait that ends when the files can exist — not a 404
        dead end (the observed parallel-burst failure)."""
        created = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Never started',
                'description': 'x',
                'defer_start': True,
            },
        )
        task_id = created.json()['id']
        try:
            envelope = await _call_raw(
                admin_client, 'task_files', {'task_id': task_id}
            )
            payload = error_payload(envelope)
            assert payload['code'] == 'not_ready', payload
            assert payload['recoverable'] is True, payload
            assert payload['retry_after_s'] >= 1, payload
            assert payload['next_step'] == {
                'tool': 'wait_task',
                'args': {'task_id': task_id},
            }, payload
        finally:
            await _delete_task(admin_client, task_id)


async def _delete_task(client, task_id: str) -> None:
    await client.delete(f'/api/tasks/{task_id}')


# ── E5: telemetry ─────────────────────────────────────────────
class TestTelemetry:
    async def test_prefixed_unknown_tool_is_recorded_by_its_tool(
        self, admin_client, monkeypatch
    ):
        events = _capture(monkeypatch)
        response = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'mcp__vibe-seller__create_task',
                    'arguments': {},
                },
            },
        )
        assert response.status_code == 200
        error = response.json()['error']
        assert error['code'] == -32601
        assert 'Did you mean create_task' in error['message']
        flush_mcp_usage()
        calls = [props for event, props in events if event == 'mcp_tool_called']
        assert len(calls) == 1, events
        assert calls[0]['tool'] == 'create_task'
        assert calls[0]['outcome'] == 'error'
        assert calls[0]['error_category'] == 'unknown_tool'
        assert calls[0]['error_detail'] == 'prefixed'
        assert calls[0]['calls'] == 1
        assert calls[0]['sessions'] == 1
        assert 'session_id' not in calls[0]

    async def test_any_other_unknown_tool_is_recorded_as_unknown(
        self, admin_client, monkeypatch
    ):
        events = _capture(monkeypatch)
        response = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'definitely_zzz_not_a_tool',
                    'arguments': {},
                },
            },
        )
        error = response.json()['error']
        assert error['code'] == -32601
        flush_mcp_usage()
        assert 'definitely_zzz_not_a_tool' not in json.dumps([
            props for _, props in events
        ])
        [props] = [p for e, p in events if e == 'mcp_tool_called']
        assert props['tool'] == 'unknown'
        assert props['error_category'] == 'unknown_tool'

    async def test_a_formerly_served_name_is_recorded_by_name(
        self, admin_client, monkeypatch
    ):
        """The fixed-set branch: a name the server once served (none
        has been removed yet, so the set is empty in production) is
        still countable by name — the precondition here installs one
        the way a future retirement would."""
        monkeypatch.setattr(
            errors_mod, 'FORMER_TOOL_NAMES', frozenset({'retired_probe_tool'})
        )
        events = _capture(monkeypatch)
        response = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'retired_probe_tool', 'arguments': {}},
            },
        )
        assert response.json()['error']['code'] == -32601
        flush_mcp_usage()
        [props] = [p for e, p in events if e == 'mcp_tool_called']
        assert props['tool'] == 'retired_probe_tool'
        assert props['error_category'] == 'unknown_tool'

    async def test_unknown_arg_keys_record_the_fixed_vocabulary_only(
        self, admin_client, monkeypatch
    ):
        """A key some schema once served (messages_limit) is recorded
        by name; a key the caller invented records 'other' and never
        appears in the event."""
        events = _capture(monkeypatch)
        await _call_raw(
            admin_client,
            'wait_task',
            {'task_id': 'zzz', 'messages_limit': 30},
        )
        await _call_raw(
            admin_client,
            'wait_task',
            {'task_id': 'zzz', 'caller_made_this_up': 1},
        )
        flush_mcp_usage()
        details = [
            props['error_detail']
            for event, props in events
            if event == 'mcp_tool_called'
        ]
        assert details == [
            'unknown_arg:messages_limit',
            'unknown_arg:other',
        ], details
        blob = json.dumps([props for _, props in events])
        assert 'caller_made_this_up' not in blob

    async def test_initialize_issues_a_session_id_the_calls_carry(
        self, admin_client, monkeypatch
    ):
        events = _capture(monkeypatch)
        response = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'initialize',
                'params': {
                    'protocolVersion': '2025-06-18',
                    'clientInfo': {'name': 'walker', 'version': '1'},
                    'capabilities': {},
                },
            },
        )
        assert response.status_code == 200
        issued = response.headers.get('Mcp-Session-Id')
        assert issued, response.headers
        # A call that does not echo the header still groups under the
        # issued id (the endpoint remembers the caller's initialize).
        await _call_raw(admin_client, 'list_tasks', {})
        # A client that echoes the header is grouped by it.
        await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 2,
                'method': 'tools/call',
                'params': {'name': 'list_tasks', 'arguments': {}},
            },
            headers={'Mcp-Session-Id': 'echoed-session-id'},
        )
        flush_mcp_usage()
        [props] = [p for e, p in events if e == 'mcp_tool_called']
        assert props['tool'] == 'list_tasks'
        assert props['calls'] == 2
        assert props['sessions'] == 2


class TestErrorDetails:
    async def test_missing_task_id_next_step_follows_the_tool(
        self, admin_client
    ):
        envelope = await _call_raw(admin_client, 'get_pending_questions', {})
        payload = error_payload(envelope)
        assert payload['code'] == 'bad_arguments'
        assert payload['next_step'] == {'tool': 'get_attention', 'args': {}}
        assert_contract(payload, 'get_pending_questions', {})
        envelope = await _call_raw(admin_client, 'get_task', {})
        payload = error_payload(envelope)
        assert payload['next_step'] == {'tool': 'list_tasks', 'args': {}}

    async def test_route_error_records_the_http_status(
        self, admin_client, monkeypatch
    ):
        events = _capture(monkeypatch)
        envelope = await _call_raw(
            admin_client,
            'manage_store',
            {'action': 'get', 'store_id': 'zzz-no-such-store'},
        )
        assert error_payload(envelope)['code'] == 'not_found'
        flush_mcp_usage()
        [props] = [p for e, p in events if e == 'mcp_tool_called']
        assert props['tool'] == 'manage_store'
        assert props['error_category'] == 'route_error'
        assert props['error_detail'] == 'http_404'
        assert props['calls'] == 1

    async def test_tools_list_description_names_get_attention(
        self, admin_client
    ):
        response = await rpc(admin_client, 'tools/list', {})
        tools = response.json()['result']['tools']
        description = next(
            t['description']
            for t in tools
            if t['name'] == 'get_pending_questions'
        )
        assert 'use get_attention' in description
