"""The scheduled jobs of one chat's Claude Code session.

``CronCreate`` jobs live inside the CLI process, and ``--resume``
restores them. So a chat with a job keeps a process: it is not closed
for being idle, and one is started again after a restart
(``app.chat_channels.follow``). The ids come from the structured results
of the CLI's own tools.
"""

from collections.abc import Awaitable, Callable
import json
import time

#: The built-in tools a chat's session has.
CRON_TOOLS = ('CronCreate', 'CronDelete', 'CronList')
#: How long after its time a one-shot job is still waited for.
ONE_SHOT_GRACE = 600
#: The same kind of failure is told to a chat at most this often.
TELL_AGAIN_SECONDS = 6 * 3600


class Jobs(dict[str, dict]):
    """Job id -> {'until': epoch seconds it is gone by, 'prompt': str}."""

    #: Stores the jobs after a change; set by the owner of the chat.
    save: Callable[[], Awaitable[None]] | None = None

    def __init__(self):
        super().__init__()
        #: Failure category -> when the chat was last told of it.
        self.told: dict[str, float] = {}

    def apply(self, tool: str, result: dict, prompt: str = '') -> bool:
        """Take in one tool result; True when the jobs changed."""
        before = dict(self)
        if tool == 'CronCreate' and result.get('id'):
            self[result['id']] = _job(result, prompt)
        elif tool == 'CronDelete' and result.get('id'):
            self.pop(result['id'], None)
        elif tool == 'CronList' and isinstance(result.get('jobs'), list):
            listed = {
                job['id']: self.get(job['id'])
                or _job(job, job.get('prompt', ''))
                for job in result['jobs']
            }
            self.clear()
            self.update(listed)
        return before != self

    def prune(self, now: float | None = None) -> bool:
        """Drop what has run out; True when something was dropped."""
        now = time.time() if now is None else now
        gone = [key for key, job in self.items() if job['until'] <= now]
        for key in gone:
            del self[key]
        return bool(gone)

    def tell(self, category: str) -> bool:
        """Whether the chat should be told of this failure now."""
        now = time.time()
        if now - self.told.get(category, 0) < TELL_AGAIN_SECONDS:
            return False
        self.told[category] = now
        return True

    def dumps(self) -> str | None:
        if not self:
            return None
        return json.dumps({'jobs': self, 'told': self.told}, ensure_ascii=False)

    def load(self, stored: str | None) -> None:
        value = json.loads(stored) if stored else {}
        self.clear()
        self.update(value.get('jobs', {}))
        self.told = value.get('told', {})


def _job(result: dict, prompt: str) -> dict:
    if result.get('recurring'):
        # The CLI's own expiry of a recurring job (30 days).
        until = time.time() + result.get('maxAgeMs', 30 * 86_400_000) / 1000
    else:
        fire = result.get('nextFireAt', time.time() * 1000) / 1000
        until = fire + ONE_SHOT_GRACE
    return {'until': until, 'prompt': prompt}
