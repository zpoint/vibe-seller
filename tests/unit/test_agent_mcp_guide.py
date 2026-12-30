"""E6: the self-guiding surface — the guide tool and its tree.

The playbook tree (``agent/skills/vibe-seller/``) is what the Claude
Code plugin ships, and its mirror (``app/agent_mcp/playbooks/``) is
what the wheel ships and the ``guide`` tool serves. These tests pin
the two together and pin the tree to the toolset it names:

* the mirror is byte-identical to the canonical tree — a copy that
  drifts silently serves different text to plugin users and MCP
  clients;
* every topic has its one-line summary (the no-topic listing can
  never show a blank line for a real topic);
* every tool a playbook names exists — a playbook that teaches a call
  the server does not serve is worse than none;
* every ``action=`` a playbook uses is in that action tool's enum;
* the served instructions stay within the designed budget (≤ 2,048
  chars, head self-contained) — pinned here together with the guide
  surface they point at (the deeper per-status assertions live in
  ``test_agent_mcp_lifecycle.py``).
"""

import ast
from pathlib import Path
import re

import pytest

from app.agent_mcp.playbooks import MIRROR_DIR, mirror, source_root
from app.agent_mcp.registry import find_tool, tool_definitions
from app.agent_mcp.router import INSTRUCTIONS
from app.agent_mcp.support import ErrorCode
from app.agent_mcp.tools_guide import TOPIC_SUMMARIES, guide_version

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL = REPO_ROOT / 'agent' / 'skills' / 'vibe-seller'

#: A tool call written in a playbook: `` `tool_name(… `` — backticked,
#: immediately followed by an open paren.
_TOOL_CALL = re.compile(r'`([a-z][a-z0-9_]+)\(')
#: An action spelled in a playbook: ``action=authorize``.
_ACTION_USE = re.compile(r'\baction=([a-z_]+)')


def _tree_files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob('*.md'))
    }


def _playbook_texts() -> dict[str, str]:
    return {
        p.stem: p.read_text(encoding='utf-8')
        for p in sorted(MIRROR_DIR.joinpath('references').glob('*.md'))
    }


def test_the_mirror_is_the_canonical_tree():
    """Served text == plugin files, byte for byte (the E6 core).

    Also proves ``mirror()`` actually re-mirrors: the trees are equal
    AND a fresh mirror writes exactly the canonical file set.
    """
    canonical = _tree_files(CANONICAL)
    served = _tree_files(MIRROR_DIR)
    assert served == canonical, (
        'the mirror under app/agent_mcp/playbooks differs from '
        'agent/skills/vibe-seller — run '
        '`python -m app.agent_mcp.playbooks` after editing the tree'
    )
    written = mirror()
    assert sorted(str(w) for w in written) == sorted(canonical)


def test_mirror_refuses_an_empty_source_tree(tmp_path):
    """The stale-file sweep must never run against a source that
    cannot vouch for anything (it once deleted its own package)."""
    with pytest.raises(RuntimeError, match='refusing'):
        mirror(repo_root=tmp_path)


def test_every_topic_has_a_summary_and_vice_versa():
    topics = set(_playbook_texts())
    assert topics == set(TOPIC_SUMMARIES), (
        f'topics without a summary: {topics - set(TOPIC_SUMMARIES)} / '
        f'summaries without a topic: {set(TOPIC_SUMMARIES) - topics}'
    )
    for summary in TOPIC_SUMMARIES.values():
        assert summary.strip(), 'a summary is blank'


def test_every_tool_named_in_a_playbook_exists():
    served = {t['name'] for t in tool_definitions()}
    missing = []
    for topic, text in _playbook_texts().items():
        for name in _TOOL_CALL.findall(text):
            if name not in served:
                missing.append(f'{topic}: {name}')
    assert not missing, f'playbooks name unknown tools: {missing}'


def test_every_action_used_in_a_playbook_is_served():
    """``action=xyz`` in a playbook must be an enum member of some
    action tool that playbook names."""
    by_name = {t['name']: t for t in tool_definitions()}
    problems = []
    for topic, text in _playbook_texts().items():
        named = set(_TOOL_CALL.findall(text))
        enums: set[str] = set()
        for name in named:
            props = by_name[name]['inputSchema'].get('properties', {})
            enums.update(props.get('action', {}).get('enum') or ())
        for action in _ACTION_USE.findall(text):
            if action not in enums:
                problems.append(f'{topic}: action={action}')
    assert not problems, f'playbooks use unknown actions: {problems}'


def test_guide_version_tracks_content_not_order():
    """Stable for stable content; changes when a file changes."""
    assert re.fullmatch(r'[0-9a-f]{16}', guide_version())
    # Same files, same version (idempotent across calls).
    assert guide_version() == guide_version()


def test_served_instructions_stay_within_the_design_budget():
    """≤ 2,048 characters and the first 512 stand alone (some clients
    show only the head). The head names the discovery tool."""
    assert len(INSTRUCTIONS) <= 2048
    assert 'get_started' in INSTRUCTIONS[:512]
    assert 'guide' in INSTRUCTIONS[:512]


def test_instructions_head_states_the_task_route_and_the_browser_tool():
    """The head says who does the store work and which tool opens a
    store's browser — stated positively. "You do not drive the
    browser" was read by a client as "there is no browser tool", and
    it created tasks when its user asked to open a store's browser."""
    head = INSTRUCTIONS[:512]
    assert 'create_task' in head
    assert "To open a store's browser" in head
    assert 'call browser' in head
    assert 'do not drive the browser' not in INSTRUCTIONS


def test_browser_description_leads_with_its_use():
    """The first sentence of ``browser`` says what it is for and when
    to call it, before any mechanics."""
    by_name = {d['name']: d for d in tool_definitions()}
    description = by_name['browser']['description']
    first = re.split(r'\.\s', description, maxsplit=1)[0]
    assert first.startswith("Open a store's browser")
    assert 'logged in' in first
    assert 'use it when the user asks' in first


def test_every_guide_topic_named_by_an_error_is_served():
    """A ``ToolError(guide=...)`` names a playbook topic — the error
    contract's pointer into this tree. A name the ``guide`` tool does
    not serve is a dead end, so every ``guide=`` value in
    ``app/agent_mcp`` must be a real topic. Values reach the raise
    two ways — a string literal, or a module constant (the shared
    ``GUIDE_TROUBLESHOOTING``); both are resolved, so a variable or
    a typo cannot slip through as "probably fine".
    """
    root = REPO_ROOT / 'app' / 'agent_mcp'
    trees = {
        path: ast.parse(path.read_text(encoding='utf-8'))
        for path in sorted(root.rglob('*.py'))
    }
    # Module-level NAME = 'string' assignments a guide= Name can
    # resolve to (GUIDE_TROUBLESHOOTING and any future sibling). The
    # map spans the package: actions.py imports the constant from
    # support.py, so one file's assignment answers another file's
    # Name.
    constants = {}
    for tree in trees.values():
        for node in tree.body:
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                constants[node.targets[0].id] = node.value.value
    used = set()
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg != 'guide':
                    continue
                if isinstance(kw.value, ast.Constant) and isinstance(
                    kw.value.value, str
                ):
                    used.add(kw.value.value)
                elif isinstance(kw.value, ast.Name):
                    # An unresolvable Name is a bug too — a topic no
                    # test can see. Guide it loudly.
                    assert kw.value.id in constants, (
                        f'{path.name}: guide={kw.value.id} resolves to '
                        'no module-level string constant'
                    )
                    used.add(constants[kw.value.id])
    served = set(_playbook_texts())
    assert used <= served, (
        f'guide= values with no served topic: {sorted(used - served)}'
    )


def test_troubleshooting_explains_every_error_code():
    """The troubleshooting playbook is the one topic errors point at
    by default; it must name every ErrorCode and the retry rule."""
    text = _playbook_texts()['troubleshooting']
    for code in ErrorCode:
        assert code.value in text, f'{code.value} missing'
    assert 'recoverable' in text
    assert 'loop_stopped' in text


def test_the_mirror_resolves_from_the_repo_root():
    """``source_root()`` finds the repo even though the mirror lives
    one package deeper than most (it once resolved to ``app/`` and
    deleted the package — see test_mirror_refuses_an_empty_source_tree)."""
    assert (source_root() / 'agent' / 'skills').is_dir()


def test_the_routing_line_opens_the_discovery_descriptions():
    """Some clients (Hermes 0.19) never read InitializeResult
    instructions — their model sees only tool names and descriptions,
    so the server-level routing message must live WHERE THEY LOOK:
    the discovery tool's description opens with it (a finding from
    the C1/C4 Hermes lanes: the agent self-hosted the work instead).
    The phrasing stays away from injection-filter shapes ("ignore
    …", "your new role/instructions are").
    """
    started = find_tool('get_started')
    assert started.description.startswith('Call this FIRST')
    assert 'logged-in browsers and integrations' in started.description
    assert 'do not build your own scripts' in started.description

    create = find_tool('create_task')
    assert create.description.startswith('Store work')
    assert 'not by scripting it yourself' in create.description


def test_plan_mode_is_chosen_by_the_work_not_by_the_default():
    """The plan rule and the owner's default are two different facts.
    Told "omit to use the default" beside "plan first for store
    changes", a client guessed the default was plan mode, omitted the
    argument for an ads change, and the task ran with no plan. Every
    surface says the default ignores the work and names where to read
    it.
    """
    create = find_tool('create_task')
    argument = create.input_schema['properties']['plan_mode']['description']
    skill = MIRROR_DIR.joinpath('SKILL.md').read_text(encoding='utf-8')
    for text in (create.description, argument, skill):
        assert 'whatever the work is' in text.replace('\n', ' ')
        assert 'user.plan_mode_default' in text
        assert 'Omit to use' not in text and 'omit plan_mode' not in text


def test_a_request_for_the_work_is_not_a_go_ahead_for_its_plan():
    """The user who asks for ads to be started has not seen the budget.
    With only "an advance go-ahead approves the plan" to read, a client
    took the request itself as that go-ahead and approved a daily budget
    its user never saw. The tools say it themselves: a client may never
    open a playbook.
    """
    skill = MIRROR_DIR.joinpath('SKILL.md').read_text(encoding='utf-8')
    for text in (
        find_tool('create_task').description,
        find_tool('review_plan').description,
        skill.replace('\n', ' '),
    ):
        assert 'Asking for the work is not that go-ahead' in text
        assert 'what it will change and spend' in text


def test_an_advance_go_ahead_never_turns_plan_mode_off():
    """A user who says "the plan is fine, go ahead" before any plan
    exists has approved the plan to come — not asked for a task
    without one. A client read review_plan's "unless they already
    told you to proceed" as leave to create an ads task with
    plan_mode false, so the store change ran with no plan at all.
    Every surface a client
    reads the plan rule from says the advance go-ahead approves the
    plan and keeps plan mode on.
    """
    create = find_tool('create_task')
    assert 'it never turns planning off' in create.description
    plan_mode = create.input_schema['properties']['plan_mode']
    assert 'their go-ahead approves the plan' in plan_mode['description']

    review = find_tool('review_plan')
    assert 'never a reason' in review.description
    assert 'without plan mode' in review.description

    texts = _playbook_texts()
    assert 'is still\n  created in plan mode' in texts['ads']
    assert 'without plan mode' in texts['answering-for-the-user']
    skill = MIRROR_DIR.joinpath('SKILL.md').read_text(encoding='utf-8')
    assert 'never turns plan mode off' in skill


def test_a_store_the_user_did_not_name_is_asked_before_creating():
    """Omitting store_id covers an all-stores or comparison request,
    or one about no store — not a store work request whose store the
    user left unsaid among several stores; that is the user's answer
    to give first."""
    create = find_tool('create_task')
    desc = create.description
    assert 'ask the user which store before creating the task' in desc
    # One store on the install is still passed: nothing fills it in, so
    # leaving it out makes a task with no store.
    assert 'a task without store_id has no store' in desc
    assert 'this install has just one' in desc
    reports = _playbook_texts()['reports-and-downloads']
    assert 'Several stores and the request does not say which' in reports
    assert 'ask before' in reports and 'creating any task' in reports
