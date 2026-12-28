"""Periodic progress while a chat's tasks run.

The server keeps the timer; the chat agent never waits or polls. One
timer per chat covers every task it watches, sub-tasks included: the
first updates come close together, later ones further apart, and a new
task brings the close ones back. While the user is talking to the bot no
update is pushed; one current update follows once the chat goes quiet.
A turn of the chat agent words each update; when nothing moved since the
last one, a fixed line goes out instead and no model is called.
"""

from dataclasses import dataclass
import os
import time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import config
from app.chat_channels.watch import family
from app.models.chat_channel import ChatWatch
from app.models.task import Task
from app.models.task_message import TaskMessage

#: Seconds between the first updates, and how long the chat must be
#: quiet before one is pushed.
PROGRESS_SECONDS = 120
#: Seconds between updates after the first ``EARLY_UPDATES``.
LATER_SECONDS = 300
EARLY_UPDATES = 3


def _seconds(name: str, default: float) -> float:
    """*default*, or env *name* on a demo/test server."""
    override = os.environ.get(name) if config.DEMO_MODE else None
    return float(override) if override else default


def first_interval() -> float:
    return _seconds('VIBE_CHAT_PROGRESS_S', PROGRESS_SECONDS)


def later_interval() -> float:
    return _seconds('VIBE_CHAT_PROGRESS_LATER_S', LATER_SECONDS)


def every(seconds: float, language: str = 'en') -> str:
    """An interval in words, for the lines that promise the next one."""
    zh = language == 'zh'
    if seconds >= 60:
        return f'{round(seconds / 60)} {"分钟" if zh else "min"}'
    return f'{round(seconds)} {"秒" if zh else "s"}'


def prompt_facts() -> dict[str, str]:
    """The values the chat prompt's progress paragraph is rendered with
    (``app/prompts/chat_channel.md``): the live cadence in words."""
    return {
        'first_every': every(first_interval()),
        'later_every': every(later_interval()),
        'early_updates': str(EARLY_UPDATES),
    }


@dataclass
class ProgressTimer:
    due: float
    #: Updates pushed in this phase.
    sent: int = 0
    #: What the last update described; None before the first.
    seen: tuple | None = None

    @classmethod
    def start(cls) -> 'ProgressTimer':
        return cls(due=time.monotonic() + first_interval())

    def interval(self, sent: int | None = None) -> float:
        """Seconds to the update after *sent* of them."""
        done = self.sent if sent is None else sent
        return first_interval() if done < EARLY_UPDATES else later_interval()

    def restart(self) -> None:
        """A new task: close updates again."""
        self.sent = 0
        self.due = min(self.due, time.monotonic() + first_interval())


async def snapshot(db: AsyncSession, tasks: list[Task]) -> tuple:
    """What would make an update say something new."""
    rows = []
    for task in sorted(tasks, key=lambda t: t.id):
        last = await db.scalar(
            select(func.max(TaskMessage.seq)).where(
                TaskMessage.task_id == task.id
            )
        )
        rows.append((task.id, task.status, last, task.todos))
    return tuple(rows)


def notice(tasks: list[Task], steps: list[str], following: float) -> str:
    """The turn that makes an agent word one update for all of them."""
    listed = '\n'.join(
        f'- "{t.title}", {t.status}'
        + (f', latest step: {step}' if step else '')
        for t, step in zip(tasks, steps, strict=True)
    )
    return (
        '[Vibe Seller notice] Progress check. Still running:\n'
        f'{listed}\n'
        'Write ONE short message covering all of them: name each task and '
        "say in the user's terms what is being found out for them and how "
        'far along it is (starting, collecting the figures, checking '
        f'them), and say the next update comes in {every(following)}. '
        "The latest step is the task agent's own working note to itself, "
        'not written for the user: never repeat or paraphrase its '
        'wording. Figures already in the note may be quoted as figures '
        'so far. Do not repeat what the notice above says was already '
        'sent.'
    )


async def running(
    sessions, watches: list[ChatWatch]
) -> tuple[list[Task], tuple]:
    """The tasks of *watches* still being worked on, and a snapshot."""
    async with sessions() as db:
        tasks = []
        for watch in watches:
            task = await db.get(Task, watch.task_id)
            if task:
                tasks += (await family(db, task)).active
        return tasks, await snapshot(db, tasks)
