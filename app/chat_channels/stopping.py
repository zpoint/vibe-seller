"""Telling a stop request apart from a failure.

A cancel that lands inside a library call can come out as that library's
own error (SQLAlchemy: "no active connection"; a socket: closed), or be
absorbed altogether. A loop that only catches errors would then carry on,
and whoever cancelled it would wait for ever. The task still knows.
"""

import asyncio


def stopping() -> bool:
    """Whether the running task was asked to cancel."""
    task = asyncio.current_task()
    return bool(task and task.cancelling())
