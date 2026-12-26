"""A connected chat bot, who may talk to it, and what it is watching."""

import uuid

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _id() -> str:
    return str(uuid.uuid4())


class ChatChannel(Base):
    """One bot per platform per install (a bot holds one connection)."""

    __tablename__ = 'chat_channels'

    platform: Mapped[str] = mapped_column(String, primary_key=True)
    # JSON of the credential fields, Fernet-encrypted.
    credentials_enc: Mapped[str] = mapped_column(Text, nullable=False)


class ChatBinding(Base):
    """An IM identity that acts as a Vibe Seller user."""

    __tablename__ = 'chat_bindings'
    __table_args__ = (UniqueConstraint('platform', 'external_id'),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    platform: Mapped[str] = mapped_column(String, nullable=False)
    external_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey('users.id'), nullable=False
    )
    # The vst_ token the chat agent calls /api/mcp with (encrypted), and
    # its row, so unbinding revokes it.
    token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    token_id: Mapped[str] = mapped_column(String, nullable=False)


class ChatWatch(Base):
    """A task a conversation created or steered: report its progress."""

    __tablename__ = 'chat_watches'
    __table_args__ = (UniqueConstraint('binding_id', 'chat_id', 'task_id'),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    binding_id: Mapped[str] = mapped_column(String, nullable=False)
    chat_id: Mapped[str] = mapped_column(String, nullable=False)
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    task_id: Mapped[str] = mapped_column(String, nullable=False)
    last_status: Mapped[str] = mapped_column(String, default='')
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    # Set once the task ended and the chat was told. The row stays a
    # while, so the chat can still be asked about it.
    reported_at: Mapped[str | None] = mapped_column(String, nullable=True)
    # JSON: the result files of a report that are already in the chat
    # (``chat_channels.inflight``).
    files_sent: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Started or steered by a scheduled turn of the chat's session: the
    # session reads it when it ends (``chat_channels.follow``).
    own: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class ChatSession(Base):
    """The Claude Code session of one chat, to be resumed."""

    __tablename__ = 'chat_sessions'

    binding_id: Mapped[str] = mapped_column(String, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False, default='')
    # The profile and model it ran under.
    launch_key: Mapped[str] = mapped_column(String, nullable=False, default='')
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[str] = mapped_column(String, nullable=False, default='')
    compacted_at: Mapped[str | None] = mapped_column(String, nullable=True)
    # JSON list of what the server sent into the chat since the agent's
    # last turn: the next user turn and the next notice wording turn are
    # told, also after a restart.
    unsent: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON list of the recent turns (user + assistant): what a fresh
    # session is given when the stored transcript cannot be resumed, also
    # after a restart.
    history: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Main-agent context size (prompt + output tokens) of the latest
    # call, from the stream usage (``app.ai.usage_meter``); idle
    # compaction only runs above ``resume.COMPACT_MIN_CONTEXT``.
    context_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # JSON of the session's scheduled jobs and the failures already told
    # (``chat_channels.jobs``).
    jobs: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON list of [run, message id] being answered; what an earlier run
    # left here was cut off by a restart.
    pending: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChatLanguage(Base):
    """What a person writes in a chat (``chat_channels.language``)."""

    __tablename__ = 'chat_languages'

    platform: Mapped[str] = mapped_column(String, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String, primary_key=True)
    sender_id: Mapped[str] = mapped_column(String, primary_key=True)
    language: Mapped[str] = mapped_column(String, nullable=False)
    seen_at: Mapped[str] = mapped_column(String, nullable=False)
