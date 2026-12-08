from datetime import UTC, datetime
import uuid

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ScheduleAttachment(Base):
    """A file every run of a schedule gets, as a task gets its uploads.

    Stored under ``data/schedule-attachments/<schedule id>/``; each run
    receives its own copy in its ``uploads/`` (app/schedule_attachments).
    """

    __tablename__ = 'schedule_attachments'

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    schedule_id: Mapped[str] = mapped_column(
        String, ForeignKey('schedules.id'), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_type: Mapped[str] = mapped_column(String, nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String, default=lambda: datetime.now(UTC).isoformat()
    )
