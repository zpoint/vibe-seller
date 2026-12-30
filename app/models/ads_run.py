"""Which local task applies an ads execution plan.

The ads service keeps the plan and decides when it needs a task; this
side keeps the one fact it alone knows: the task it started for the
plan (app/ads_plan_tasks.py).
"""

from datetime import UTC, datetime

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _now() -> str:
    return datetime.now(UTC).isoformat()


class AdsPlanLaunch(Base):
    """The task started to apply one execution plan.

    ``task_id`` is deliberately not a foreign key: a person may delete
    the task, and then the plan, still open, may have another.
    """

    __tablename__ = 'ads_plan_launches'

    plan_id: Mapped[str] = mapped_column(String, primary_key=True)
    task_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    created_at: Mapped[str] = mapped_column(String, default=_now)
