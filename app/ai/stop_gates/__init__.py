"""Deterministic gates that run at ``set_task_result``.

Each gate returns either ``None`` (pass / not applicable) or a
``GateDeny`` carrying a structured reason the agent will see when
``set_task_result`` raises 400. Per-task attempt counts live in
``_attempts`` so each gate stays soft: the agent gets one chance to
fix, then the second call is allowed through.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from sqlalchemy import event

from app.ai.skill_gate_loader import discover_skill_gates, load_gate_from_path
from app.ai.skill_gate_utils import find_skill_md, parse_skill_gates
from app.config import DATA_DIR
from app.models.task import TERMINAL_STATES, Task
from app.plugins import registered_gates

# Module-level attempt counter, keyed by (task_id, gate_name). Lost
# on server restart, which is fine — the agent session would also be
# torn down.
_attempts: dict[tuple[str, str], int] = {}


@dataclass(frozen=True)
class GateDeny:
    """Reason a gate denied the result.

    ``reason`` is prose for the agent. ``gaps`` is the same refusal as
    data — one entry per unmet item — so the server can persist it
    alongside the retained submission and later ship it as the caveat
    list on an INCOMPLETE outcome. Optional: a gate that has no natural
    item list leaves it empty and only its prose is kept.

    ``contradictions`` is the subset of ``gaps`` that are not "unfinished"
    but "cannot be true" — figures that disagree with each other, or a
    change the user did not approve. Same one round as every gap; what
    is left after it is marked with a banner at the top of the result,
    so it cannot pass silently.
    """

    gate: str
    reason: str
    gaps: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()


def record_attempt(task_id: str, gate: str) -> int:
    """Increment and return the attempt count for (task_id, gate)."""
    key = (task_id, gate)
    _attempts[key] = _attempts.get(key, 0) + 1
    return _attempts[key]


def attempt_count(task_id: str, gate: str) -> int:
    """The attempts recorded for (task_id, gate) so far — 0 = never.

    A peek, not an increment: a gate that wants to stay silent after
    its round (:mod:`.wait_condition`) reads this to learn whether
    ``apply_round`` already spent it, without touching the count."""
    return _attempts.get((task_id, gate), 0)


def forget_attempt(task_id: str, gate: str) -> None:
    """Drop one (task, gate) counter: the next problem gets its round."""
    _attempts.pop((task_id, gate), None)


def reset_attempts(task_id: str) -> None:
    """Drop all attempt counters for a task: when a result is accepted
    (the next turn gets its own round), when the task ends, and when it
    is deleted or retried — keeping the dict bounded over a long-running
    server."""
    for key in [k for k in _attempts if k[0] == task_id]:
        _attempts.pop(key, None)


@event.listens_for(Task.status, 'set')
def _forget_on_terminal(target: Task, value, oldvalue, _initiator) -> None:
    new = str(value) if value is not None else ''
    old = str(oldvalue) if oldvalue is not None else ''
    if new in TERMINAL_STATES and old not in TERMINAL_STATES and target.id:
        reset_attempts(target.id)


# The ad skills whose deliverable is an audit report file.
AD_SKILLS = frozenset({'amazon-ads', 'noon-ads', 'qianniu-ads'})


def contradiction_banner(contradictions) -> str:
    """Header marking a delivered report whose own numbers disagree.

    Prepended by ``set_task_result`` when an agent never resolved a
    contradiction. The report still ships — trapping the run helps nobody
    — but it may not ship looking clean. Each item states its own
    problem, so the header stays generic: it once explained one specific
    check (search-term vs targeting spend) and mislabelled every other
    gap, such as a bid applied at a different value than approved.
    """
    items = '\n'.join(f'- {c}' for c in contradictions)
    return (
        '> ⚠️ **本报告有未解决的问题，请先核对以下各项，再据此操作：**\n'
        '> **This report has unresolved problems — check each item '
        'below before acting on it:**\n>\n'
        f'{items}\n\n'
    )


# ── Durable per-task skill bindings ──────────────────────────────────
#
# Skill loads are tracked per SESSION (claude_backend hooks), but the
# gate contract is per TASK: a follow-up that goes straight to editing
# the report without re-loading the skill must still face the gates the
# original session bound. (The hole this closes: a surgical fix session
# submitted with ZERO skill gates because nothing in that session had
# loaded the skill — gate coverage depended on a runtime accident.)
# Bindings persist as one newline-separated file per task under
# ``data/gate_bindings/`` — server-owned space the agent never touches
# (unlike the task dir, which the workspace-hygiene step tells the
# agent to clean before the final submit). A RETRY clears them (in
# ``app.task_delete.clear_gate_state``, where the retry already clears
# the attempt counters and the frozen approval): retry is a fresh
# start, and a run that never loaded the skill must not be checked by
# its gates.

GATE_BINDINGS_DIR = DATA_DIR / 'gate_bindings'
_TASK_ID_SAFE_RE = re.compile(r'[^A-Za-z0-9_-]')


def _bindings_path(task_id: str):
    safe = _TASK_ID_SAFE_RE.sub('_', task_id)
    return GATE_BINDINGS_DIR / safe


def record_skill_load(task_id: str, skill: str) -> None:
    """Durably bind ``skill`` to ``task_id`` (idempotent, best-effort).

    Called from the PreToolUse hook when a session loads a skill; IO
    errors are swallowed — a failed write degrades to the old
    session-only behaviour, never blocks the agent.
    """
    if not task_id or not skill:
        return
    try:
        path = _bindings_path(task_id)
        existing = recorded_skills(task_id)
        if skill in existing:
            return
        GATE_BINDINGS_DIR.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as f:
            f.write(skill + '\n')
    except OSError:  # pragma: no cover — best-effort persistence
        pass


def recorded_skills(task_id: str) -> frozenset[str]:
    """All skills ever bound to ``task_id``, across sessions/restarts."""
    try:
        text = _bindings_path(task_id).read_text(encoding='utf-8')
    except OSError:
        return frozenset()
    return frozenset(s.strip() for s in text.splitlines() if s.strip())


def clear_skill_bindings(task_id: str) -> None:
    """Remove the binding file (task deletion)."""
    try:
        _bindings_path(task_id).unlink(missing_ok=True)
    except OSError:  # pragma: no cover
        pass


# ── Skill-declared gate registry ────────────────────────────────────
#
# Domain gates run only when a skill the session loaded DECLARES them
# in its SKILL.md frontmatter (``gates: [ad_changes, ad_coverage]``).
# This keeps ``set_task_result`` free of task-type special cases: a
# task that loaded no gate-declaring skill gets none. Names below are the public contract skills use.


def get_registered_gates() -> dict[str, object]:
    """Name → gate module for every skill-declarable gate.

    Gate modules MUST expose exactly
    ``check(result_text, task_id=None, rules=None) -> GateDeny | None``.
    ``set_task_result`` always calls it positionally with all three args
    (``gate.check(final_result, task_id, rules)``); a gate that ignores
    ``task_id``/``rules`` keeps them as defaulted params rather than
    dropping them, so the positional call can never raise ``TypeError``.

    The set is populated by plugins through the
    :mod:`app.plugins` registry (OSS gates via the builtin plugin;
    any customer gates via their own externally-installed plugin wheels) — core no longer
    hardcodes the gate list, so excising a customer is "don't install
    its wheel", not "edit this dict".
    """
    return registered_gates()


def resolve_skill_gates(
    loaded_skills,
    workspace_dir,
) -> list:
    """Return (name, module) for every gate declared by a loaded skill.

    Reads each loaded skill's SKILL.md frontmatter ``gates:`` list
    (same inline-list format as ``requires:``) and maps the names
    through :func:`get_registered_gates`. Unknown names are ignored
    (a skill must not be able to break submits by typo). Order is
    deterministic (sorted by gate name) and duplicates collapse.
    """

    registry = get_registered_gates()
    # Scan the skill tree ONCE per resolve (not once per declared gate) —
    # gate name -> file for every skill-bundled gate.
    skill_gate_files = discover_skill_gates()
    resolved: dict[str, object] = {}
    for skill in sorted(loaded_skills):
        skill_md = find_skill_md(workspace_dir, skill)
        if skill_md is None:
            continue
        for gate_name in parse_skill_gates(skill_md):
            # Prefer a skill-bundled gate (loaded once from its file at
            # startup; restart to update); else a core/plugin registry gate.
            path = skill_gate_files.get(gate_name)
            module = (
                load_gate_from_path(gate_name, path)
                if path
                else registry.get(gate_name)
            )
            if module is not None:
                resolved[gate_name] = module
    return sorted(resolved.items())
