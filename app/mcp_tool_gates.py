"""Which in-task MCP tools a task is shown, from the facts of its launch.

A tool that can only fail in a task is not offered to it: the agent
never spends a turn on it, and the tool list it reads describes the job
in front of it. Each gate below is the condition the tool's own route
accepts a call under (``app/routers/tasks_schedule_state.py``,
``app/routers/ads.py``, ``app/ai/tool_call_guards.py``) — a hidden tool
is one the server would refuse anyway, never one a prompt or skill
could still use.

The launching server reads the facts from the database
(``app/ai/claude_backend_mcp.py``) and hands them to the stdio process
as ``--task-context``; the process filters ``tools/list`` and refuses a
call to a hidden tool with the reason below. A pure module: the stdio
process imports it without the app's database graph.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

_SCHEDULE_STATE = (
    'vibe_seller_get_schedule_state',
    'vibe_seller_set_schedule_state',
)
_STORE_AD_WORK = (
    'vibe_seller_declare_ad_task',
    'vibe_seller_sync_ad_tables',
)
#: The tools that reach the ads service.
_ADS_SERVICE = (
    'vibe_seller_ads_call',
    'vibe_seller_ads_workspace_call',
    'vibe_seller_ads_upload',
)


@dataclass(frozen=True)
class TaskContext:
    """The launch facts the gates read."""

    #: The task was started by a schedule (``Task.schedule_id``).
    scheduled: bool = False
    #: The task works on one store (``Task.store_id``).
    store: bool = False
    #: Its schedule runs once per store with no store of its own
    #: (all-stores, ``phase_mode='fanout'``).
    fanout: bool = False
    #: Its store is authorized with the ads service.
    ads_api: bool = False
    #: The ads workspace is turned on for this install.
    ads_workspace: bool = False

    def to_arg(self) -> str:
        """The ``--task-context`` value: ``scheduled=1,store=0,…``."""
        return ','.join(
            f'{f.name}={int(getattr(self, f.name))}' for f in fields(self)
        )

    @classmethod
    def from_arg(cls, arg: str) -> TaskContext:
        """Parse :meth:`to_arg`'s output; a name it does not know raises.

        Every fact is required: a launcher that left one out would
        silently hide (or show) a tool, so a partial value is refused.
        """
        known = {f.name for f in fields(cls)}
        values: dict[str, bool] = {}
        for item in arg.split(','):
            name, sep, raw = item.partition('=')
            if not sep or name not in known or raw not in ('0', '1'):
                raise ValueError(f'bad --task-context item {item!r}')
            values[name] = raw == '1'
        missing = known - values.keys()
        if missing:
            raise ValueError(f'--task-context lacks {sorted(missing)}')
        return cls(**values)


def hidden_reason(tool: str, ctx: TaskContext) -> str | None:
    """Why *tool* is not offered to a task with *ctx*; None when it is."""
    if tool in _SCHEDULE_STATE and not ctx.scheduled:
        return (
            'schedule state carries a cursor from one run of a schedule '
            'to its next, and this task was not started by a schedule'
        )
    if tool == 'vibe_seller_get_new_emails' and not (
        ctx.scheduled and ctx.store
    ):
        return (
            "it reads the mail that reached a store's mailboxes since "
            "that store's last scheduled run, and this task is not a "
            "store's scheduled run; vibe_seller_email_info describes the "
            'mailboxes this task can read'
        )
    if tool == 'vibe_seller_register_finalize' and not (
        ctx.scheduled and ctx.fanout
    ):
        return (
            'a finalize step follows the per-store runs of an all-stores '
            'schedule, and this task does not belong to one'
        )
    if tool in (*_STORE_AD_WORK, *_ADS_SERVICE) and not ctx.store:
        return (
            "advertising is worked in each store's own task, and this "
            'task has no store; a sub-task for the store does that work'
        )
    if tool == 'vibe_seller_ads_call' and not ctx.ads_api:
        return (
            "this task's store is not authorized with the ads service, so "
            'it has no Ads API'
        )
    if (
        tool in ('vibe_seller_ads_workspace_call', 'vibe_seller_ads_upload')
        and not ctx.ads_workspace
    ):
        return 'the ads workspace is not turned on'
    return None


def hidden_refusal(tool: str, reason: str) -> str:
    """The error text for a call to a tool this task is not offered."""
    return f'{tool} is not available in this task: {reason}.'


def ads_tools_offered(ctx: TaskContext) -> list[str]:
    """The ads service's tools a task with *ctx* is offered."""
    return [t for t in _ADS_SERVICE if hidden_reason(t, ctx) is None]
