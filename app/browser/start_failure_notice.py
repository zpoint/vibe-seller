"""Tell the team when a store-browser start ended a task.

The second half of the typed browser-start failure contract
(:mod:`app.browser.start_failure`): the task page shows the failure
card, and the same reason goes out through the team's existing chat
bots (Settings → Integrations → chat bots: WeCom / Feishu / DingTalk /
Slack group robots, :mod:`app.notifiers`) — the channel the team
already reads, not a new one. The agent cannot send it: it was stopped
before its next turn, by design.

One message per store and failure code in :data:`DEDUPE_WINDOW_S`: a
fan-out whose every sub-task hits the same Ziniao 2FA prompt is one
problem for a person to fix, not ten messages. Sends run in the
background — the start route answers the wrapper without waiting on a
webhook.
"""

import asyncio
import logging
import time

from sqlalchemy import select

from app.browser.inject.errors import InjectError
from app.browser.vendors import vendor_spec
from app.database import async_session
from app.models.chat_bot import ChatBot
from app.notifiers import base as notifiers

logger = logging.getLogger(__name__)

DEDUPE_WINDOW_S = 30 * 60

# (store_id, code) → monotonic time of the last notice.
_last_sent: dict[tuple[str, str], float] = {}
# Keep a reference to every in-flight send (asyncio holds tasks weakly).
_pending: set[asyncio.Task] = set()

_GENERIC_CLIENT_ZH = '浏览器客户端'


def _vendor_zh(backend: str | None) -> str:
    spec = vendor_spec(backend) if backend else None
    return spec.display_name_zh if spec else _GENERIC_CLIENT_ZH


def notice_text(
    *,
    task_title: str,
    store_name: str,
    backend: str | None,
    exc: InjectError,
) -> str:
    """The chat-bot message for a task a failed browser start ended."""
    vendor = _vendor_zh(backend)
    if exc.code == 'NEEDS_HUMAN_LOGIN':
        reason = f'店铺「{store_name}」的{vendor}账号需要二次验证/重新登录'
        action = (
            f'请在运行 Vibe Seller 的电脑上打开{vendor}客户端，登录并完成'
            '验证，然后在任务页点「重试」，或回复任务让 AI 接着做。'
        )
    else:
        reason = f'店铺「{store_name}」的浏览器没能启动（{exc.code}）'
        action = f'原因：{exc}\n处理好后在任务页点「重试」。'
    return f'【Vibe Seller】任务「{task_title}」已停止：{reason}。\n{action}'


async def _send_all(text: str) -> None:
    async with async_session() as db:
        bots = (await db.execute(select(ChatBot))).scalars().all()
        targets = [
            (b.name, b.platform, b.webhook_url, b.secret, b.keyword)
            for b in bots
        ]
    for name, platform, url, secret, keyword in targets:
        try:
            ok, err = await notifiers.send_message(
                platform, url, secret, text, keyword=keyword
            )
        except Exception:
            logger.exception('browser-start notice to bot %s failed', name)
            continue
        if not ok:
            logger.warning(
                'browser-start notice to bot %s failed: %s', name, err
            )


async def notify_start_failure(
    *,
    task_title: str,
    store_id: str,
    store_name: str,
    backend: str | None,
    exc: InjectError,
) -> asyncio.Task | None:
    """Send the notice to every configured chat bot, once per window.

    Returns the background send task (tests await it), or None when a
    notice for this store and code already went out in the window.
    """
    key = (store_id, exc.code)
    now = time.monotonic()
    last = _last_sent.get(key)
    if last is not None and now - last < DEDUPE_WINDOW_S:
        return None
    _last_sent[key] = now
    text = notice_text(
        task_title=task_title,
        store_name=store_name,
        backend=backend,
        exc=exc,
    )
    logger.info('browser-start notice for store %s: %s', store_name, text)
    task = asyncio.create_task(_send_all(text))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return task
