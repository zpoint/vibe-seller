"""The wait rule for background work: come back on a cadence, not polling.

Two rules live here:

- **An unbounded foreground ``sleep`` while background work is pending
  is denied.** A foreground ``sleep 200`` blocks for the full 200s even
  when the work finished in 60: its completion notice is delivered only
  after the Bash call returns. The threshold is the wait cadence
  (``HEARTBEAT_TIMEOUT_MS``): a delay up to the cadence is acceptable by
  design — the completion notice may wait for the current call to
  return — so only sleeps LONGER than the cadence are denied, and the
  deny message states the rule. Narrow on purpose: only a ``sleep`` in
  command position, only in a foreground call, and only while the
  session tracks background work it launched.

- **``WAIT_FOR_BACKGROUND`` is the wait rule itself** — the text the
  Bash deny and the Stop gate both hand the agent. It replaces what the
  rule used to say ("wait in short steps, a ``sleep`` under 30s, then
  check again"): that advice WAS the polling it meant to prevent —
  measured on real runs, agents followed it into a per-minute model call
  for the whole duration of a background job, and the old 30s sleep
  deny pushed them into sub-30s polls of the same shape. The rule now
  states the goal, not a mechanism: come back about every cadence or on
  completion, judge real progress from evidence that fits the work, and
  step in when it isn't real. No tool is named — the agent picks
  whatever mechanism its runtime actually offers. The cadence is what
  keeps a mid-wait user message unblocked (a blocking wait can hold it
  until the wait returns) and what must stay under every silence bound
  that could reap a parked session: the CLI stream-idle watchdog
  (``CLAUDE_STREAM_IDLE_TIMEOUT_MS``, default 420s), the quiescence
  watchdog's hard idle (``VIBE_TURN_HARD_IDLE_S``, default 600s) and
  the stall reaper's silence bound built on the first. A test server
  may shrink the cadence (``VIBE_BG_WAIT_HEARTBEAT_MS``) together with
  those bounds, keeping the same ratios. Timing value only, never
  behaviour.
"""

import os
import re

from app.ai.shell_patterns import COMMAND_PREFIX

#: The wait cadence: roughly how often an agent waiting on background
#: work should come back to it (production cap 2 minutes — a blocking
#: wait can hold a mid-wait user message until it returns, so the cap is
#: what keeps the user unblocked; a 30-minute job then costs ~15 model
#: calls, not one per few seconds). Doubles as the foreground-sleep deny
#: threshold: a notice may wait for the current call to return, so
#: delays up to the cadence are fine and only longer sleeps are denied.
#: Must stay well under every silence bound that could reap a parked
#: session — see the module docstring; pinned by unit test.
HEARTBEAT_TIMEOUT_MS = int(
    os.environ.get('VIBE_BG_WAIT_HEARTBEAT_MS', '120000')
)

#: The pinned CLI's own foreground Bash default (verified from the
#: Bash tool's runtime doc: "timeout is in milliseconds: default
#: 120000, max 600000 for a foreground command"; a call that sets no
#: timeout carries no ``timeout`` key in tool_input, so this is the
#: bound an absent value means). At the production cadence (120s) the
#: default is exactly at the cadence, so only explicitly longer
#: foreground calls are ever refused.
DEFAULT_FOREGROUND_TIMEOUT_MS = 120_000

WAIT_FOR_BACKGROUND = (
    'Background work reports back on its own: its completion notice '
    'arrives between your tool calls, so keep working on anything else '
    'left to do, and never spend a model call every few seconds '
    'checking on it. A subagent needs no wait of yours — its return IS '
    'the wait; never poll one. When nothing else is left, settle into '
    'ONE wait that brings you back about every '
    f'{HEARTBEAT_TIMEOUT_MS // 1000} seconds — or the moment the work '
    'finishes, whichever comes first — and no oftener: every return '
    'costs a model call, so do not peek between returns and do not '
    'stack watchers on the same work — one thing watching is one '
    'thing waking you. However you best arrange that with the tools '
    'you have. Each time you come back, you know what this work '
    'should be producing: look at whatever evidence fits it (its '
    'output files, its log, the page, the process) and judge whether '
    "it is genuinely moving forward. If it isn't, or a notice you "
    'expected never came, step in — restart the work, fix it, or '
    'take it over yourself. On each return, say briefly how it is '
    'going and go back to waiting — save the full account for when '
    'the work is done.'
)

_SLEEP_INVOCATION = re.compile(
    COMMAND_PREFIX + r'sleep\s+(\d+(?:\.\d+)?)([smhd]?)\b'
)
_SLEEP_UNIT_S = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}


def _sleep_deny_threshold_s() -> float:
    """Foreground sleeps longer than the wait cadence are denied."""
    return HEARTBEAT_TIMEOUT_MS / 1000


def check_blocking_sleep(command: str, pending: str | None) -> str | None:
    """Deny a foreground ``sleep`` longer than the cadence while
    background work is pending.

    ``pending`` names the still-running subagents / background commands
    (``None`` or empty when there are none). A delay up to the cadence
    is acceptable by design (the completion notice waits for the current
    call), so the old flat 30s threshold — which pushed agents into
    sub-30s polling — is gone; only unbounded long sleeps are denied.
    """
    if not command or not pending:
        return None
    threshold = _sleep_deny_threshold_s()
    for m in _SLEEP_INVOCATION.finditer(command):
        seconds = float(m.group(1)) * _SLEEP_UNIT_S[m.group(2)]
        if seconds > threshold:
            return (
                f'Blocked: `sleep {m.group(1)}{m.group(2)}` while '
                f'background work you launched is still running '
                f'({pending}). ' + WAIT_FOR_BACKGROUND
            )
    return None


def long_sleep_deny(tool_input: dict, async_agents) -> tuple | None:
    """``(label, reason)`` for the Bash PreToolUse hook, else ``None``.

    A backgrounded sleep blocks nothing, so ``run_in_background`` passes.
    ``async_agents`` is the session's pending map (id → name).
    """
    if tool_input.get('run_in_background'):
        return None
    pending = ', '.join(v or k for k, v in (async_agents or {}).items())
    reason = check_blocking_sleep(tool_input.get('command', ''), pending)
    return ('long-sleep', reason) if reason else None


def bash_timeout_deny(
    tool_input: dict, async_agents, already_refused: bool
) -> tuple | None:
    """``(label, reason)`` while background work is pending and a
    FOREGROUND Bash call declares a bound longer than the wait cadence.

    A mid-wait user message waits for a foreground call to return, so
    the cadence is only real if foreground bounds respect it while the
    agent waits on background work. Judged ONLY on the declared bound
    — ``tool_input.timeout``, with the CLI's own default standing in
    when it is absent — never on the command text. One round, like
    every gate: the first such call is refused with the wait rule as
    the reason, and the agent then decides (a call of the same shape
    passes afterwards; ``already_refused`` is the session's memory of
    the first refusal).
    """
    if already_refused or tool_input.get('run_in_background'):
        return None
    if not async_agents:
        return None
    timeout = tool_input.get('timeout')
    try:
        bound = (
            int(timeout)
            if timeout is not None
            else (DEFAULT_FOREGROUND_TIMEOUT_MS)
        )
    except (TypeError, ValueError):
        return None
    if bound <= HEARTBEAT_TIMEOUT_MS:
        return None
    pending = ', '.join(v or k for k, v in (async_agents or {}).items())
    return (
        'wait-cadence',
        'Blocked: a foreground Bash call bounded at '
        f'{bound}ms while background work you launched is still '
        f'running ({pending}). A user message that arrives mid-wait '
        'waits for a foreground call to return, so while you wait, a '
        'foreground bound must stay at about the wait cadence '
        f'({HEARTBEAT_TIMEOUT_MS}ms) — or run the call in the '
        'background. ' + WAIT_FOR_BACKGROUND,
    )
