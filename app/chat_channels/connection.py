"""One platform's connection: its state and the loop that runs it."""

import asyncio
from functools import partial
import logging

from app import telemetry_chat
from app.chat_channels import delivery
from app.chat_channels.base import ChannelRefused, ChatAdapter
from app.chat_channels.stopping import stopping

logger = logging.getLogger(__name__)

MAX_BACKOFF = 60


class Channel:
    """One platform's connection, kept open until told otherwise."""

    def __init__(self, adapter: ChatAdapter):
        self.adapter = adapter
        #: connecting | connected | retrying | stopped
        self.state = 'connecting'
        #: A stable code the UI translates, when stopped or a refused send.
        self.error: str | None = None
        self.task: asyncio.Task | None = None
        #: The row state follows every outbound send.
        adapter.on_send = partial(delivery.note_send, self)


async def hold(manager, channel: Channel) -> None:
    """Run the adapter until its connection drops, again with backoff;
    a refused connection stops it for good."""
    adapter = channel.adapter
    delay = 1
    while not stopping():

        def ready() -> None:
            nonlocal delay
            delay = 1
            channel.state, channel.error = 'connected', None
            telemetry_chat.channel_connected(adapter.platform)
            # Anything that ended while the bot was away is due now.
            manager._wake()
            manager._spawn(
                manager.messages.tell_cut_off(adapter, manager.delivering)
            )

        async def received(message) -> None:
            manager._spawn(manager.handle(adapter, message))

        try:
            await adapter.run(ready, received)
        except ChannelRefused as refused:
            telemetry_chat.channel_disconnected(adapter.platform, refused.code)
            channel.state, channel.error = 'stopped', refused.code
            logger.warning('%s bot stopped: %s', adapter.platform, refused)
            return
        except Exception as error:
            logger.warning('%s bot dropped: %s', adapter.platform, error)
        if stopping():
            return
        if channel.state == 'connected':
            telemetry_chat.channel_disconnected(adapter.platform, 'dropped')
        channel.state = 'retrying'
        await asyncio.sleep(delay)
        delay = min(delay * 2, MAX_BACKOFF)
