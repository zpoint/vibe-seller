from datetime import UTC, datetime
import uuid

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class User(Base):
    __tablename__ = 'users'

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(
        String, unique=True, nullable=True
    )
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False, default='member')
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    plan_mode_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    debug_mode: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    default_profile_id: Mapped[str] = mapped_column(
        String(50), nullable=False, default='default'
    )
    # When on, changing the default profile also re-pins this user's
    # schedules that carry a concrete ai_profile_id to the new default
    # (rows left as 'default'/NULL already inherit and are untouched).
    sync_profile_to_schedules: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Settings → Remote Control's one-time web-access poll: the answer
    # once given (NULL = still to ask). See app/routers/web_access_poll.py.
    web_access_poll_answer: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    # The UI language tag this user last used, as their page reported
    # it (app/user_language.py). Text a service writes for this person —
    # the ads service's — is asked for in it. NULL until their page
    # first reports it.
    ui_language: Mapped[str | None] = mapped_column(String(35), nullable=True)
    created_at: Mapped[str] = mapped_column(
        String, default=lambda: datetime.now(UTC).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String, default=lambda: datetime.now(UTC).isoformat()
    )
