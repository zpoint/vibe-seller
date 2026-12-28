"""What a chat platform stand-in gives the shared chat e2e.

A stand-in speaks its platform's real wire protocol on 127.0.0.1; the
server under test is pointed at it with ``VIBE_<PLATFORM>_API_URL``.
Subclass, implement ``start`` / ``stop`` / ``deliver``, and call
``record_text`` / ``record_file`` for what the bot sends.
"""

from abc import ABC, abstractmethod
import threading
import time


class ChatStandIn(ABC):
    #: The adapter's platform id.
    platform: str
    #: What an admin would paste in Settings for this bot.
    credentials: dict[str, str]
    #: False where group members cannot send files to a bot.
    group_files = True
    #: True when the stand-in shows cards and can click them.
    cards_supported = False

    def __init__(self):
        self._lock = threading.Condition()
        self._texts: dict[str, list[str]] = {}
        self._files: dict[str, list[tuple[str, bytes]]] = {}
        self._times: dict[str, list[float]] = {}
        self._cards: dict[str, list[tuple[str, list[str]]]] = {}
        #: The body of each card shown.
        self.card_bodies: list[str] = []
        #: What the bot changed a clicked card to say.
        self.settled: list[str] = []

    @property
    @abstractmethod
    def url(self) -> str:
        """The base URL the server under test connects to."""

    def env(self) -> dict[str, str]:
        return {f'VIBE_{self.platform.upper()}_API_URL': self.url}

    @abstractmethod
    def start(self) -> None:
        """Listen. ``url`` is valid afterwards."""

    @abstractmethod
    def stop(self) -> None:
        """Stop listening."""

    @abstractmethod
    def deliver(
        self,
        sender: str,
        *,
        text: str = '',
        group: str | None = None,
        file: tuple[str, bytes] | None = None,
    ) -> None:
        """*sender* writes to the bot (in *group*, mentioning it, or in
        private): text, or a file (name, bytes)."""

    def click(
        self,
        sender: str,
        card_id: str,
        choice: int,
        *,
        group: str | None = None,
    ) -> None:
        """*sender* presses button *choice* of a card."""
        raise NotImplementedError

    # ── What the bot sent ────────────────────────────────

    def record_card(
        self, chat_id: str, card_id: str, labels: list[str]
    ) -> None:
        with self._lock:
            self._cards.setdefault(chat_id, []).append((card_id, labels))
            self._lock.notify_all()

    def cards(self, chat_id: str) -> list[tuple[str, list[str]]]:
        """(card id, button labels) of every card shown in *chat_id*."""
        with self._lock:
            return list(self._cards.get(chat_id, ()))

    def record_text(self, chat_id: str, text: str) -> None:
        """A final reply or a push (not a progress placeholder)."""
        with self._lock:
            self._texts.setdefault(chat_id, []).append(text)
            self._times.setdefault(chat_id, []).append(time.time())
            self._lock.notify_all()

    def record_file(self, chat_id: str, name: str, data: bytes) -> None:
        with self._lock:
            self._files.setdefault(chat_id, []).append((name, data))
            self._lock.notify_all()

    def texts(self, chat_id: str) -> list[str]:
        with self._lock:
            return list(self._texts.get(chat_id, ()))

    def timeline(self, chat_id: str) -> list[tuple[float, str]]:
        """Every text to *chat_id* with when it arrived."""
        with self._lock:
            return list(
                zip(self._times.get(chat_id, ()), self._texts.get(chat_id, ()))
            )

    def files(self, chat_id: str) -> list[tuple[str, bytes]]:
        with self._lock:
            return list(self._files.get(chat_id, ()))

    def wait(self, predicate, timeout: float):
        """The first truthy ``predicate()`` as messages arrive."""
        deadline = time.monotonic() + timeout
        with self._lock:
            while True:
                value = predicate()
                if value:
                    return value
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._lock.wait(min(left, 2))
