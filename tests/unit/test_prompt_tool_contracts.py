"""What a task is told must match what it can do.

Every task header × every kind of task, assembled by the real builder
and checked against the tool list the real in-task MCP server would
offer that task. Plus the same names in shipped skills and knowledge,
which an agent reads mid-run. A renamed tool or argument, a tool hidden
from a task that is still told to call it, or a template slot nobody
filled fails here, whichever text it comes from.
"""

import itertools
from pathlib import Path
import re

import pytest

from app import mcp_server
from app.ai.claude_backend_mcp import task_tool_context
from app.mcp_tool_schemas import TOOLS
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
)
from app.models.task import Task
from app.task_runner import TaskHeader, build_system_extra
from tests.unit import test_prompt_assembly as assembly

pytestmark = pytest.mark.unit

# The assembly snapshots' own database and store fixtures.
_patch_async_session = assembly._patch_async_session
store = assembly.store

ROOT = Path(__file__).resolve().parents[2]
ARGS_OF = {
    t['name']: set(t['inputSchema'].get('properties', {})) for t in TOOLS
}
TOOL_RE = re.compile(r'vibe_seller_[a-z0-9_]*[a-z0-9]')
CALL_RE = re.compile(r'(vibe_seller_[a-z0-9_]+)\(([^()]*=[^()]*)\)')
SLOT_RE = re.compile(r'\{[a-z_]+\}')

# A tool a text names without telling this task to call it.
DESCRIPTIVE = {
    # "these ad tables are updated by <tool> — never write there".
    ('vibe_seller_sync_ad_tables', 'all-stores'),
}

# kind -> (has a store, schedule phase mode, planner)
KINDS = {
    'task': (True, None, False),
    'sub-task': (True, None, False),
    'all-stores task': (False, None, False),
    'fire': (True, PhaseMode.SINGLE, False),
    'per-store fire': (True, PhaseMode.FANOUT, False),
    'all-stores fire': (False, PhaseMode.SINGLE, False),
    'store planner': (True, PhaseMode.SINGLE, True),
    'per-store planner': (False, PhaseMode.FANOUT, True),
    'all-stores planner': (False, PhaseMode.SINGLE, True),
    'store tidy': (True, 'catalog', False),
    'shared tidy': (False, 'catalog', False),
}


def _bad_calls(text: str) -> list[str]:
    """``tool(arg=…)`` mentions naming a tool or argument not offered."""
    bad = []
    for name, args in CALL_RE.findall(text):
        for arg in re.findall(r'(?:^|,)\s*([a-z_]+)\s*=', args):
            if arg not in ARGS_OF.get(name, set()):
                bad.append(f'{name}({arg}=…)')
    return bad


async def _add_task(maker, store, kind: str, plan_mode: bool) -> Task:
    has_store, mode, planner = KINDS[kind]
    async with maker() as db:
        if await db.get(type(store), store.id) is None:
            db.add(
                type(store)(**{
                    c.name: getattr(store, c.name)
                    for c in store.__table__.columns
                    if getattr(store, c.name) is not None
                })
            )
        schedule_id = SYSTEM_CATALOG_SYNC_ID if mode == 'catalog' else None
        if mode and mode != 'catalog':
            sched = Schedule(
                title='weekly',
                schedule_type='weekly',
                schedule_time='03:00',
                store_id=(
                    store.id if has_store and mode == PhaseMode.SINGLE else None
                ),
                phase_mode=mode,
                created_by='user-1',
            )
            db.add(sched)
            await db.flush()
            schedule_id = sched.id
        task = Task(
            title='Check widget-006 stock',
            description='Check it',
            store_id=store.id if has_store else None,
            parent_task_id='parent-1' if kind == 'sub-task' else None,
            schedule_id=schedule_id,
            is_plan_only=planner,
            plan_mode=plan_mode or planner,
            plan='1. Look',
            created_by='user-1',
            status='pending',
        )
        db.add(task)
        await db.commit()
    return task


@pytest.mark.parametrize('kind', KINDS)
async def test_every_prompt_names_only_what_the_task_can_call(
    _patch_async_session,
    store,
    monkeypatch,
    kind,
):
    problems = []
    for header, plan_mode in itertools.product(TaskHeader, [False, True]):
        task = await _add_task(_patch_async_session, store, kind, plan_mode)
        bundle = await build_system_extra(
            task,
            store if task.store_id else None,
            header=header,
            store_emails=[],
        )
        context = await task_tool_context(task.id)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', context)
        offered = {t['name'] for t in mcp_server._visible_tools()}
        text = bundle.system_extra + '\n' + bundle.prompt
        shape = 'all-stores' if not task.store_id else 'store'
        for name in sorted(set(TOOL_RE.findall(text)) - offered):
            # The image tool is capability-gated; its breadcrumb says so.
            if name == 'vibe_seller_generate_image':
                continue
            if (name, shape) not in DESCRIPTIVE:
                problems.append(f'{header}: names {name}, not offered')
        problems += [f'{header}: {c}' for c in _bad_calls(text)]
        problems += [f'{header}: unfilled {s}' for s in SLOT_RE.findall(text)]
    assert not problems, sorted(set(problems))


def test_shipped_texts_name_real_tools_and_arguments():
    """Skills, knowledge and playbooks are read mid-run like the prompt."""
    problems = []
    for folder in ('app/prompts', 'app/skills_v2', 'app/knowledge', 'agent'):
        for path in (ROOT / folder).rglob('*.md'):
            text = path.read_text(encoding='utf-8')
            where = path.relative_to(ROOT)
            problems += [
                f'{where}: no tool {name}'
                for name in set(TOOL_RE.findall(text)) - set(ARGS_OF)
            ]
            problems += [f'{where}: {c}' for c in _bad_calls(text)]
    assert not problems, sorted(problems)
