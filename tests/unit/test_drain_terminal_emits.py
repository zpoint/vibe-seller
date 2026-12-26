"""``drain_terminal_emits`` returns once the emits have finished.

The set it watches is emptied by done callbacks, so there is a moment
where an emit is finished but still listed. A drain entered then has to
return, not spin: it runs in the teardown of every unit test.
"""

from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]

# One turn of the loop runs the emit to completion and leaves its done
# callbacks queued. A drain that spins never yields, so no asyncio
# timeout could end it: it runs in a child that can be killed.
_DRAIN_A_FINISHED_EMIT = """
import asyncio
import app.ai  # first: telemetry_tasks alone meets an import cycle
from app import telemetry_tasks

async def emit():
    pass

async def main():
    telemetry_tasks._spawn_emit(asyncio.get_running_loop(), emit())
    await asyncio.sleep(0)
    (task,) = telemetry_tasks._pending_terminal_emits
    assert task.done()
    await telemetry_tasks.drain_terminal_emits()

asyncio.run(main())
"""


def test_drain_returns_when_a_finished_emit_is_still_listed():
    result = subprocess.run(
        [sys.executable, '-c', _DRAIN_A_FINISHED_EMIT],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
