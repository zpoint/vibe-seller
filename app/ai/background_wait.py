"""The wait rule for background work: come back on a cadence, not polling.

The rules that live here:

- **An unbounded foreground ``sleep`` while background work is pending
  is denied.** A foreground ``sleep 200`` blocks for the full 200s even
  when the work finished in 60: its completion notice is delivered only
  after the Bash call returns. Sleeps LONGER than the wait cadence
  (``HEARTBEAT_TIMEOUT_MS``) are denied every time, with the rule as
  the message. Narrow on purpose: only a ``sleep`` in command position,
  only in a foreground call, and only while the session tracks
  background work it launched.

- **Any foreground wait while background work is pending is refused
  once per wait episode** (:func:`foreground_wait_deny`). Ending the
  turn is the wait — the completion notice and the system check-in
  bring the agent back — so a sleep-and-check inside the turn only
  holds the user's messages and spends calls; a sleep bounded at the
  cadence is also auto-backgrounded by the CLI at its own timeout and
  becomes one more task to wake on. Refused once, then the agent
  decides.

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

#: THE wait cadence — the one number every wait behaviour derives
#: from: the system heartbeat that wakes a session parked on open
#: work, the over-cadence foreground-Bash refusal threshold, the
#: long-sleep deny threshold, and the cadence rendered into the wait
#: rule text and the refusal texts. Production default 2 minutes: a
#: blocking wait can hold a mid-wait user message until it returns,
#: so the cadence is what keeps the user unblocked (a 30-minute job
#: then costs ~15 model calls, not one per few seconds). INVARIANT:
#: the cadence must stay well under every silence bound that could
#: reap a parked session — the CLI stream-idle watchdog (420s), the
#: quiescence watchdog's hard idle (600s) and the stall reaper's
#: silence bound (780s); pinned by unit test with a 2x margin. Test
#: servers shrink it via ``VIBE_BG_WAIT_HEARTBEAT_MS`` together with
#: those bounds, keeping the ratios. Timing value only, never
#: behaviour. No other literal for this concept lives anywhere in
#: ``app/`` — everything reads :func:`heartbeat_ms`.
HEARTBEAT_TIMEOUT_MS = int(
    os.environ.get('VIBE_BG_WAIT_HEARTBEAT_MS', '120000')
)


def heartbeat_ms() -> int:
    """The one accessor for the wait cadence (see HEARTBEAT_TIMEOUT_MS)."""
    return HEARTBEAT_TIMEOUT_MS


#: The pinned CLI's own foreground Bash default (verified from the
#: Bash tool's runtime doc: "timeout is in milliseconds: default
#: 120000, max 600000 for a foreground command"). The guard judges
#: only the DECLARED bound — an absent timeout always passes — so
#: this constant takes no part in any refusal; it exists to be
#: pinned by unit test against the production cadence: at 120s the
#: default sits exactly at the cadence, and a future CLI default
#: ABOVE the cadence would let an undeclared call outlive it (the
#: failing pin says to re-examine, not to quietly refuse).
DEFAULT_FOREGROUND_TIMEOUT_MS = 120_000

WAIT_FOR_BACKGROUND = (
    'Background work reports back on its own: its completion notice '
    'arrives between your tool calls, so keep working on anything else '
    'left to do, and never spend a model call every few seconds '
    'checking on it. A subagent needs no wait of yours — its return IS '
    'the wait; never poll one. When nothing else is left, end your '
    'turn: that is the wait, and it needs nothing from the user. The '
    "session stays open, and the work's completion notice — or, while "
    'it still runs, a system check-in about every '
    f'{HEARTBEAT_TIMEOUT_MS // 1000} seconds — brings you '
    'back. Do not wait inside your turn instead (a sleep, a polling '
    'loop, a watcher of your own on the same work): a wait inside '
    "your turn holds the user's messages until it returns, and every "
    'extra return costs a model call, so do not peek between returns. '
    'Each time you come back, you know what this work '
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
    return heartbeat_ms() / 1000


def check_blocking_sleep(command: str, pending: str | None) -> str | None:
    """Deny a foreground ``sleep`` longer than the cadence while
    background work is pending — every time, since such a sleep holds
    the user's messages past the cadence.

    ``pending`` names the still-running subagents / background commands
    (``None`` or empty when there are none). A shorter sleep is not
    judged here: it is refused once per wait episode as a wait inside
    the turn (:func:`foreground_wait_deny`), then the agent decides.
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


#: A ``sleep`` that is a step of the command: at its start, after a
#: separator, or as a loop/branch body (``do sleep 5``).
_WAIT_STEP = re.compile(
    r'(?:^|[;&|\n(`{])\s*(?:(?:do|then|else|sudo|time|exec|nohup)\s+)*'
    r'sleep\s+\d'
)


def foreground_wait_deny(tool_input: dict, async_agents) -> tuple | None:
    """``(label, reason)`` when a FOREGROUND call waits (sleeps) while
    tracked background work is pending, else ``None``.

    Any length, not only over the cadence: a sleep-and-check inside the
    turn is not how this session waits — ending the turn is (the
    completion notice and the system check-in bring the agent back),
    and a foreground sleep bounded at the cadence is auto-backgrounded
    by the CLI at its own timeout, becoming one more task to wake on.
    The CALLER refuses this once per wait episode (the same one
    teaching the Stop refusal gives — see
    ``claude_backend_subagents._wait_taught_episode``); after that the
    agent decides. A backgrounded call passes: it blocks nothing.
    """
    if tool_input.get('run_in_background') or not async_agents:
        return None
    command = tool_input.get('command') or ''
    if not _WAIT_STEP.search(command):
        return None
    pending = ', '.join(v or k for k, v in async_agents.items())
    return (
        'foreground-wait',
        'Blocked: a wait inside your turn while background work you '
        f'launched is still running ({pending}). ' + WAIT_FOR_BACKGROUND,
    )


def bash_timeout_deny(
    tool_input: dict, async_agents, refused_shapes
) -> tuple | None:
    """``(label, reason)`` when a FOREGROUND Bash call DECLARES a
    bound longer than the wait cadence — unconditionally, whether or
    not background work is pending yet.

    Inside a foreground call neither the user's message nor the
    system heartbeat can reach the agent, so an over-cadence
    foreground bound is refused wherever it appears: long work should
    run in a way that keeps the agent reachable, coming back about
    every heartbeat. Judged ONLY on the DECLARED bound — an absent
    ``timeout`` always passes (the agent asked for no wait; the CLI's
    own default is the CLI's, not a declared wait, and at the
    production cadence it sits exactly at the cadence — pinned by
    unit test) — never on the command text. One round per CALL SHAPE,
    like every gate: each over-cadence declared call is refused once
    with the wait rule as the reason, and the agent then decides —
    resubmitting the same command passes, while a different
    over-cadence command later gets its own one refusal
    (``refused_shapes`` is the session's memory of refused commands;
    a refusal spent early must not open the door to every later
    blocking wait).
    """
    command = tool_input.get('command') or ''
    if command in refused_shapes or tool_input.get('run_in_background'):
        return None
    timeout = tool_input.get('timeout')
    if timeout is None:
        return None
    try:
        bound = int(timeout)
    except (TypeError, ValueError):
        return None
    if bound <= heartbeat_ms():
        return None
    pending = ', '.join(v or k for k, v in (async_agents or {}).items())
    scope = (
        f' while background work you launched is still running ({pending})'
        if pending
        else ''
    )
    return (
        'wait-cadence',
        'Blocked: a foreground Bash call has a declared timeout of '
        f'{bound}ms{scope}. A user message that arrives mid-wait '
        'waits for a foreground call to return, so a foreground call '
        'must return within the wait cadence '
        f'({heartbeat_ms()}ms). A step that ends within the cadence — '
        'a command with its own deadline (for example '
        f'`curl --max-time {heartbeat_ms() // 1000}`), or work you '
        f'expect to take well under {heartbeat_ms()}ms — runs in the '
        'foreground with no declared timeout, or one no larger than '
        f'{heartbeat_ms()}ms. Only work that may outlive the cadence '
        'goes to the background. ' + WAIT_FOR_BACKGROUND,
    )
