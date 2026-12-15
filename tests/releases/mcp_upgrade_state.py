#!/usr/bin/env python3
"""What an external MCP agent set up on the OLD release must survive
an upgrade to the NEW one — and keep working there.

Two halves, driven by ``tests/releases/test_cli_upgrade_restart.sh``
around its upgrade step (stdlib only: the script runs on whatever
python3 the runner has, not on either release's venv):

``setup``   on the OLD release: mint a ``vst_`` token, then create a
            schedule and a task through ``/api/mcp`` — the way an
            external agent does. Their ids (and the token) go to a
            state file.

``verify``  on the NEW release, with the SAME token: ``tools/list``
            answers and includes the new tools; ``get_started``
            reflects the schedule; an old-client ``get_task_log``
            call carrying the removed ``messages_limit`` argument
            still succeeds (the one-release grace path); the old task
            is still readable through ``get_task``.

The new tool names come from the MCP redesign (PR 2's registry):
``get_started``, ``guide``, ``integration``, ``ads_api``. If PR 2
renames one, NEW_TOOLS below is the one place to fix.
"""

import argparse
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

#: The tools the NEW release must serve that the OLD one did not.
NEW_TOOLS = ('get_started', 'guide', 'integration', 'ads_api')

#: The argument a pre-0.4.x client still sends (removed in #414); the
#: NEW release's grace path accepts it for one cycle.
REMOVED_ARG = 'messages_limit'

#: One cookie jar for the whole process: the admin login's session
#: must survive turning auth on — the token mint that follows is the
#: first request that needs it.
_JAR = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPCookieProcessor(_JAR),
)


def _request(
    port: int, method: str, path: str, body: dict | None, token: str | None
) -> tuple[int, dict | list | None]:
    """One JSON request; returns (status, parsed body)."""
    url = f'http://127.0.0.1:{port}{path}'
    data = json.dumps(body).encode('utf-8') if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header('Content-Type', 'application/json')
    if token:
        request.add_header('Authorization', f'Bearer {token}')
    # A shell-level proxy must not intercept loopback.
    try:
        with _OPENER.open(request, timeout=30) as response:
            parsed = json.loads(response.read() or b'null')
            return response.status, parsed
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b'null')
        except (json.JSONDecodeError, ValueError):
            return exc.code, None


def _rpc(port: int, token: str, method: str, params: dict) -> dict:
    """One JSON-RPC call; returns the result object."""
    status, body = _request(
        port,
        'POST',
        '/api/mcp',
        {
            'jsonrpc': '2.0',
            'id': int(time.time() * 1000) % 10**9,
            'method': method,
            'params': params,
        },
        token,
    )
    if status != 200 or not isinstance(body, dict) or 'result' not in body:
        raise SystemExit(
            f'{method} failed on port {port}: '
            f'status={status} body={json.dumps(body)[:400]}'
        )
    return body['result']


def _tool_result(result: dict) -> dict:
    """A tools/call result's text content, parsed when it is JSON."""
    text = next(
        (
            block.get('text', '')
            for block in result.get('content') or []
            if isinstance(block, dict) and block.get('type') == 'text'
        ),
        '',
    )
    if result.get('isError'):
        raise SystemExit(f'tool call answered isError: {text[:400]}')
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {'text': text}


def do_setup(port: int, state_path: str) -> None:
    status, _ = _request(
        port,
        'POST',
        '/api/auth/login',
        {
            'identifier': 'admin@vibe-seller.local',
            'password': 'admin',
        },
        None,
    )
    if status != 200:
        raise SystemExit(f'admin login failed on port {port}: {status}')
    status, _ = _request(
        port, 'PUT', '/api/settings', {'auth_required': 'true'}, None
    )
    if status != 200:
        raise SystemExit(f'turning auth on failed: {status}')
    status, body = _request(
        port,
        'POST',
        '/api/auth/tokens',
        {'name': 'mcp-upgrade-state', 'expires_in_days': 1},
        None,
    )
    if status != 200 or not body or not body.get('token'):
        raise SystemExit(f'minting a token failed: {status} {body}')
    token = body['token']
    status, store_body = _request(port, 'GET', '/api/stores', None, token)
    stores = (
        store_body
        if isinstance(store_body, list)
        else ((store_body or {}).get('stores', []))
    )
    store_id = stores[0]['id'] if stores else None
    schedule_args = {
        'title': 'Upgrade state check',
        'description': 'The daily digest this upgrade must keep',
        'schedule_type': 'days',
        'schedule_time': '09:00',
        **({'store_id': store_id} if store_id else {}),
    }
    try:
        schedule = _tool_result(
            _rpc(
                port,
                token,
                'tools/call',
                {
                    'name': 'create_schedule',
                    'arguments': {**schedule_args, 'paused': True},
                },
            )
        )
    except SystemExit:
        # An older release may not know `paused`: create it live (a
        # daily 9:00 fire inside a test window is the acceptable cost)
        # rather than fail the whole upgrade check on it.
        schedule = _tool_result(
            _rpc(
                port,
                token,
                'tools/call',
                {
                    'name': 'create_schedule',
                    'arguments': schedule_args,
                },
            )
        )
    task = _tool_result(
        _rpc(
            port,
            token,
            'tools/call',
            {
                'name': 'create_task',
                'arguments': {
                    'title': 'Upgrade state task',
                    'description': 'A task created on the old release',
                    **({'store_id': store_id} if store_id else {}),
                },
            },
        )
    )
    state = {
        'token': token,
        'schedule_id': schedule.get('id') or schedule.get('schedule_id'),
        'task_id': task.get('id') or task.get('task_id'),
        'schedule_title': 'Upgrade state check',
        'schedule_type': schedule_args['schedule_type'],
        'schedule_time': schedule_args['schedule_time'],
    }
    with open(state_path, 'w', encoding='utf-8') as handle:
        json.dump(state, handle)
    print(
        f'mcp state on old release: schedule {state["schedule_id"]}, '
        f'task {state["task_id"]}'
    )


def do_verify(port: int, state_path: str) -> None:
    with open(state_path, encoding='utf-8') as handle:
        state = json.load(handle)
    token = state['token']

    # The old task first: pure state survival, checkable on any tree.
    task = _tool_result(
        _rpc(
            port,
            token,
            'tools/call',
            {
                'name': 'get_task',
                'arguments': {'task_id': state['task_id']},
            },
        )
    )
    if task.get('id') != state['task_id']:
        raise SystemExit(
            f'get_task did not return the old task: {json.dumps(task)[:300]}'
        )

    listed = _rpc(port, token, 'tools/list', {})
    names = {tool.get('name') for tool in listed.get('tools', [])}
    missing = [name for name in NEW_TOOLS if name not in names]
    if missing:
        raise SystemExit(
            f'tools/list after the upgrade is missing {missing} '
            f'(served: {sorted(names)})'
        )

    started = _tool_result(
        _rpc(
            port,
            token,
            'tools/call',
            {
                'name': 'get_started',
                'arguments': {},
            },
        )
    )
    # get_started SUMMARISES schedules by design ({count, next}); the
    # detail lives in list_schedules. The check is the spec's: the
    # summary reflects a schedule, and the old schedule's id and cron
    # survive unchanged.
    schedules_summary = (
        started.get('schedules') if isinstance(started, dict) else None
    )
    summary_count = (
        schedules_summary.get('count')
        if isinstance(schedules_summary, dict)
        else None
    )
    if summary_count is None or int(summary_count) < 1:
        raise SystemExit(
            'get_started does not reflect the schedule created on the '
            f'old release: {json.dumps(started)[:400]}'
        )
    listed_schedules = _tool_result(
        _rpc(
            port,
            token,
            'tools/call',
            {
                'name': 'list_schedules',
                'arguments': {},
            },
        )
    )
    schedules_list = (
        listed_schedules.get('schedules')
        if isinstance(listed_schedules, dict)
        else listed_schedules
    )
    if not isinstance(schedules_list, list):
        schedules_list = []
    old = next(
        (s for s in schedules_list if s.get('id') == state['schedule_id']),
        None,
    )
    if old is None:
        raise SystemExit(
            'list_schedules does not return the schedule created on '
            f'the old release ({state["schedule_id"]}): '
            f'{json.dumps(schedules_list)[:400]}'
        )
    if (
        old.get('schedule_type') != state['schedule_type']
        or old.get('schedule_time') != state['schedule_time']
    ):
        raise SystemExit(
            'the old schedule changed across the upgrade: '
            f'{json.dumps(old)[:300]}'
        )

    log = _rpc(
        port,
        token,
        'tools/call',
        {
            'name': 'get_task_log',
            'arguments': {
                'task_id': state['task_id'],
                REMOVED_ARG: 20,
            },
        },
    )
    if log.get('isError'):
        raise SystemExit(
            f'an old-client {REMOVED_ARG} call failed on the new '
            f'release: {json.dumps(log)[:400]}'
        )
    print(
        'mcp state across the upgrade: token works, new tools served, '
        'get_started reflects the schedule, the removed-arg grace '
        'path answers, the old task is readable'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('half', choices=('setup', 'verify'))
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--state', required=True)
    args = parser.parse_args()
    if args.half == 'setup':
        do_setup(args.port, args.state)
    else:
        do_verify(args.port, args.state)
    return 0


if __name__ == '__main__':
    sys.exit(main())
