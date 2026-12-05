from datetime import UTC, datetime
import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.text_utils import SafeText
from app.utils.timezone import get_server_timezone


def _default_timezone() -> str:
    return get_server_timezone()


class Schedule(Base):
    __tablename__ = 'schedules'

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    store_id: Mapped[str | None] = mapped_column(
        String, ForeignKey('stores.id'), nullable=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    platform: Mapped[str | None] = mapped_column(String, nullable=True)
    country: Mapped[str | None] = mapped_column(String, nullable=True)
    plan: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    # Background a run reads beside the prompt — a README of what the
    # conversation that drafted this schedule learned (pages, filters,
    # formulas, recipients). Every task this schedule fires gets it in
    # its system prompt (``build_system_extra``), so the prompt stays a
    # short instruction. See app/routers/schedule_drafts.py.
    context: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    # The conversation this schedule was saved from (a chat draft), so
    # each shows the other. No FK: deleting the task leaves the
    # schedule, which then says its source is gone.
    source_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    schedule_type: Mapped[str] = mapped_column(
        String, nullable=False
    )  # 'minutes' | 'hours' | 'days' | 'weekly' | 'monthly'
    schedule_time: Mapped[str] = mapped_column(
        String, nullable=False
    )  # 'HH:MM' or 'HH:MM:SS'  (ignored for minutes/hours)
    schedule_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # 1-7 for weekly (ISO: Mon=1, Sun=7), 1-31 for monthly
    interval_value: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )  # e.g. every N minutes/hours/days
    # Python-side default resolves to the server's IANA zone at insert
    # time (not hardcoded). Router may still pre-resolve to respect
    # AppSettings['default_schedule_timezone'] when set.
    timezone: Mapped[str] = mapped_column(
        String, nullable=False, default=_default_timezone
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    plan_mode: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    ai_profile_id: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default='default'
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    phase_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default='fanout'
    )  # PhaseMode enum: 'fanout' | 'two_phase'
    staleness_check: Mapped[str | None] = mapped_column(
        String(32), nullable=True, default=None
    )  # StalenessCheck enum or None
    # Retired: the post-task reflection phase is gone. Still mapped so
    # inserts satisfy the NOT NULL column existing databases carry.
    skip_reflection: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Run a fanout batch's per-store children ONE AT A TIME, in store
    # order, instead of all at once. Every store on the machine shares
    # one anti-detect client, and two stores driving the same portal at
    # the same moment starve each other (a 60 s launch lock, then two
    # half-logged-in sessions). A cron time cannot stagger a fanout —
    # it fires every store in the same instant — so the stagger lives
    # here and is enforced by the task queue
    # (``TaskQueueScheduler._serial_sibling_ahead``), which derives it
    # from the batch's own rows: nothing to recover after a restart.
    fanout_serial: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Optional parent "reduce" step for a fanout schedule. When set,
    # after EVERY per-store child of a fired batch reaches a terminal
    # status, finalize_reaper creates ONE no-store task whose
    # description is this text, handed a batch_results.json describing
    # each child. The framework makes no decision about what to do
    # with the results — retry/summarize/publish/notify is entirely
    # the prompt's job. Null ⇒ no finalize step (default fanout).
    # See app/scheduler/finalize_reaper.py.
    finalize_description: Mapped[str | None] = mapped_column(
        SafeText, nullable=True
    )
    # When this schedule STARTED owing a finalize step (ISO-8601 UTC),
    # stamped on the empty → non-empty transition of the field above.
    #
    # Exists because the reaper's eligibility test used to be "the
    # batch's children are all terminal and no finalize task exists" —
    # and before the field was set, NO batch had one. So setting it for
    # the first time made every batch the schedule had ever produced
    # eligible in the same instant: one PUT spawned ten finalize tasks,
    # over batches a month old whose task workspaces were long deleted,
    # saturating agent concurrency for twenty minutes.
    #
    # "Which batches does this schedule owe a finalize for?" is a fact
    # about WHEN the step was configured, and nothing recorded it. A
    # batch that finished before this instant was complete without one.
    # Deliberately NOT ``updated_at``: that moves on every edit, so
    # renaming a schedule would silently strand an in-flight batch.
    finalize_enabled_at: Mapped[str | None] = mapped_column(
        String, nullable=True
    )
    # Plan lifecycle — see app/plan_states.py for the state machine.
    plan_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default='none'
    )
    # Monotonic plan counter: bumped on every proposal (the planner's
    # hand-off) and every approval, so one planned-and-approved plan
    # reads 2. Also the optimistic-lock token for PUT and for
    # approve / request-changes (clients send the version they read).
    plan_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    # Points to the currently-running plan-only Task (if any).
    current_planning_task_id: Mapped[str | None] = mapped_column(
        String, nullable=True
    )
    plan_error: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    # Why the plan failed, as a code the UI translates
    # (app.plan_states.PlanFailure); plan_error keeps the detail.
    plan_error_code: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )
    # Review schedules only: the plan a planner wrote, waiting for the
    # owner's approval (plan_status='pending_approval'). Never fired —
    # approval moves it into ``plan``.
    proposed_plan: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    # The owner's "request changes" text, handed to the next planner.
    plan_feedback: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    created_by: Mapped[str] = mapped_column(
        String, ForeignKey('users.id'), nullable=False
    )
    created_at: Mapped[str] = mapped_column(
        String, default=lambda: datetime.now(UTC).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String, default=lambda: datetime.now(UTC).isoformat()
    )
