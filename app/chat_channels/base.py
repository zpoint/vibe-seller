"""The contract one IM platform implements."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class CredentialField:
    """One value the admin pastes from the platform's bot page."""

    key: str
    label: str
    secret: bool = False


@dataclass(frozen=True)
class Attachment:
    """A file or image on an inbound message, not yet downloaded."""

    name: str
    #: Opaque to everyone but the adapter that produced it.
    ref: str


@dataclass(frozen=True)
class Card:
    """A question with buttons (``ChatAdapter.send_question``)."""

    #: Server-made, unique; ``[0-9a-f]``, 32 characters.
    id: str
    #: The task's name.
    title: str
    text: str
    #: What each button stands for, at most six.
    choices: tuple[str, ...]
    #: The button captions, one per choice: the choices themselves when
    #: they fit, else "1", "2", ... with the list in ``text``.
    buttons: tuple[str, ...]
    #: What the reader writes, 'zh' or 'en': for the adapter's own words.
    language: str = 'zh'


@dataclass(frozen=True)
class Pick:
    """A click on one of a card's buttons."""

    card_id: str
    #: Index into ``Card.choices``.
    choice: int


@dataclass(frozen=True)
class Inbound:
    """A message someone sent to the bot: text, files, or both."""

    message_id: str
    sender_id: str
    chat_id: str
    is_group: bool
    text: str
    #: Whatever the adapter needs to answer this very message.
    reply_to: str
    files: tuple[Attachment, ...] = ()
    #: Set for a button click; ``text`` is then empty.
    picked: Pick | None = None
    #: True when the message carried audio (a voice message or clip).
    voice: bool = False
    #: True when that audio had no readable transcript; the server says
    #: so (also next to a text caption, which is still answered).
    voice_unread: bool = False


class ChannelRefused(Exception):
    """The platform rejected the connection; retrying cannot help.

    ``code`` is stable and translated by the UI.
    """

    def __init__(self, code: str, detail: str = ''):
        super().__init__(detail or code)
        self.code = code


#: Stable code shown on the channel row when the platform refuses to let
#: the bot send (missing send permission/scope).
SEND_PERMISSION_DENIED = 'send_permission_denied'


class SendRefused(Exception):
    """The platform refused an outgoing message: the bot may not send.

    Unlike :class:`ChannelRefused` the connection stays up; the row shows
    the code until a later send succeeds.
    """

    def __init__(self, code: str = SEND_PERMISSION_DENIED, detail: str = ''):
        super().__init__(detail or code)
        self.code = code


OnMessage = Callable[[Inbound], Awaitable[None]]
OnReady = Callable[[], None]


class ChatAdapter(ABC):
    """One live bot connection."""

    #: Stable id used in routes and rows.
    platform: str
    fields: tuple[CredentialField, ...]
    #: Longest a streamed reply may stay open, in seconds.
    reply_window: float
    #: Used until a chat has shown which language it writes.
    default_language: str = 'zh'
    #: Longest card body the platform shows in full.
    card_text_chars: int = 1000

    def button_width(self, count: int) -> int:
        """Columns a button shows of its caption when a card has *count*
        buttons (a CJK character takes two)."""
        return 24

    def __init__(self, credentials: dict[str, str]):
        self.credentials = credentials
        #: Set by the manager: called with a :class:`SendRefused` code
        #: when a send is refused, or ``None`` after a send succeeds.
        self.on_send: Callable[[str | None], None] | None = None

    @classmethod
    def bot_identity(cls, credentials: dict[str, str]) -> tuple:
        """What names the bot in its credentials: a new secret for the
        same bot leaves it unchanged."""
        return tuple(credentials.get(f.key) for f in cls.fields if not f.secret)

    @abstractmethod
    async def run(self, on_ready: OnReady, on_message: OnMessage) -> None:
        """Hold ONE connection until it drops.

        Returns when the connection closed and should be reopened;
        raises :class:`ChannelRefused` when it should not.
        """

    @abstractmethod
    async def reply(self, message: Inbound, text: str, *, final: bool) -> None:
        """Answer *message*; non-final calls show progress in place."""

    @abstractmethod
    async def send(self, chat_id: str, is_group: bool, text: str) -> None:
        """Send without a message to answer (task finished, etc.)."""

    @abstractmethod
    async def download(self, attachment: Attachment) -> bytes:
        """The bytes of an inbound attachment (decrypted)."""

    async def download_named(self, attachment: Attachment) -> tuple[str, bytes]:
        """``download`` plus the file's name. Override where the platform
        tells the name only when the file is fetched."""
        return attachment.name, await self.download(attachment)

    async def send_question(
        self, chat_id: str, is_group: bool, card: Card
    ) -> bool:
        """Show *card* with native buttons. Optional.

        False when the platform cannot (no buttons, text or labels too
        long, permission missing, refused): the server then sends a
        numbered list instead. A click comes back through ``run`` as an
        ``Inbound`` with ``picked`` set, the clicker as ``sender_id`` and
        a ``message_id`` unique to that click.
        """
        return False

    async def settle_question(
        self, message: Inbound, card: Card, note: str
    ) -> None:
        """Optional: mark the clicked card (*note*: what was chosen).

        Called at once for an accepted click, before any agent turn, so a
        platform's short update window can be met.
        """
        return None

    @abstractmethod
    async def send_file(
        self, chat_id: str, is_group: bool, name: str, data: bytes
    ) -> None:
        """Deliver a file (a task's result) into a chat."""
