"""The wait rule for background work: one bounded wait, not polling.

Two rules live here:

- **A long plain ``sleep`` while background work is pending is denied.**
  A foreground ``sleep 200`` blocks for the full 200s even when the work
  finished in 60: its completion notice is delivered only after the Bash
  call returns. Narrow on purpose: only a ``sleep`` in command position,
  only at or above the threshold, only in a foreground call, and only
  while the session tracks background work it launched — short poll
  sleeps (``sleep 20`` between page checks) are untouched.

- **``WAIT_FOR_BACKGROUND`` is the sanctioned shape of the wait** — the
  text the Bash deny and the Stop gate both hand the agent. It replaces
  what the rule used to say ("wait in short steps, a ``sleep`` under 30s,
  then check again"): that advice WAS the polling it meant to prevent —
  measured on real runs, agents followed it into a per-minute model call
  for the whole duration of a background job. The wait that costs one
  model call per heartbeat and can never hang the agent is the CLI's own
  ``run_in_background`` machinery: one detached Bash call capped at
  ``HEARTBEAT_TIMEOUT_MS`` (2 minutes in production — a blocking wait
  can hold a mid-wait user message until it returns, so the cap is what
  keeps the user unblocked) whose command exits the moment the work
  finishes or fails. The CLI re-invokes the agent when that command
  exits AND when the timeout stops it — the timeout return is the
  heartbeat. Every return is a health check against the work's real
  output, because the thing being waited on (a script against a live
  site) can die, hang or produce garbage while claiming nothing is
  wrong. Subagents are out of scope: a subagent's return IS the wait.
"""

import os
import re

from app.ai.shell_patterns import COMMAND_PREFIX

#: The heartbeat the wait rule prescribes: how long a bounded background
#: wait may run before the CLI stops it and re-invokes the agent (its
#: health-check moment). Production cap 2 minutes — a blocking wait can
#: hold a mid-wait user message until it returns, so the cap is what
#: keeps the user unblocked; a 30-minute job then costs ~15 model calls,
#: not one per few seconds. It must stay well under every silence bound
#: that could reap the session: the CLI stream-idle watchdog
#: (``CLAUDE_STREAM_IDLE_TIMEOUT_MS``, default 420s), the quiescence
#: watchdog's hard idle (``VIBE_TURN_HARD_IDLE_S``, default 600s) and
#: the stall reaper's silence bound built on the first. A test server
#: may shrink it (``VIBE_BG_WAIT_HEARTBEAT_MS``) together with those
#: bounds, keeping the same ratios. Timing value only, never behaviour.
HEARTBEAT_TIMEOUT_MS = int(
    os.environ.get('VIBE_BG_WAIT_HEARTBEAT_MS', '120000')
)

WAIT_FOR_BACKGROUND = (
    'A subagent or background command reports back on its own: its '
    'completion notice arrives between your tool calls, so keep working '
    'on anything else left to do. A subagent needs no wait of yours — '
    'its return IS the wait; never poll one. For a Bash background job, '
    'wait with ONE bounded background call: Bash `run_in_background: '
    f'true` with `timeout` around {HEARTBEAT_TIMEOUT_MS}, whose command '
    'exits the moment the work finishes or fails — the CLI re-invokes '
    'you on exit, and again at the timeout; that timeout return is your '
    'heartbeat, never a check every few seconds at the model level. On '
    "every return, verify progress against the work's real output — the "
    'files it should be producing, its process state, its log — and '
    'intervene at once if it died, is producing nothing or garbage, or '
    'has stalled: no new output across two heartbeats. Judge what quiet '
    'means before calling it a stall — a long page load or a rate-limit '
    'cool-down is quiet but healthy. Intervening means restart it, fix '
    'it, or take the work over. Never one plain long `sleep N`: the '
    'notice cannot reach you while a foreground command is blocking.'
)

_SLEEP_INVOCATION = re.compile(
    COMMAND_PREFIX + r'sleep\s+(\d+(?:\.\d+)?)([smhd]?)\b'
)
_SLEEP_UNIT_S = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}
LONG_SLEEP_S = 30


def check_blocking_sleep(command: str, pending: str | None) -> str | None:
    """Deny a long ``sleep`` in *command* while background work is pending.

    ``pending`` names the still-running subagents / background commands
    (``None`` or empty when there are none).
    """
    if not command or not pending:
        return None
    for m in _SLEEP_INVOCATION.finditer(command):
        seconds = float(m.group(1)) * _SLEEP_UNIT_S[m.group(2)]
        if seconds >= LONG_SLEEP_S:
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
