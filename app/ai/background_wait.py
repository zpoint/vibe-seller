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
    return heartbeat_ms() / 1000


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
        'Blocked: a foreground Bash call bounded at '
        f'{bound}ms{scope}. A user message that arrives mid-wait '
        'waits for a foreground call to return, so while you wait, a '
        'foreground bound must stay at about the wait cadence '
        f'({heartbeat_ms()}ms) — or run the call in the '
        'background. A long declared bound belongs only on work you '
        'expect to run that long: an ordinary command needs no '
        'declared timeout, and long work goes to the background. '
        + WAIT_FOR_BACKGROUND,
    )
