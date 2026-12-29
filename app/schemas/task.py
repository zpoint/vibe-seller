from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from app.text_utils import SafeStr

#: What an unknown field is told to point to, for the names an agent
#: reaches for by instinct. A task created with its brief under a key
#: the schema never had used to lose the whole brief silently (the
#: unknown key was dropped, the task ran on its title alone) — the
#: refusal names the field and where the brief belongs, so one round
#: fixes it.
_FIELD_HINTS = {
    'prompt': "the task's brief goes in 'description'",
    'text': "the task's brief goes in 'description'",
    'body': "the task's brief goes in 'description'",
    'details': "the task's brief goes in 'description'",
    'brief': "the task's brief goes in 'description'",
    'task': "the task's brief goes in 'description'",
    'store': "the store's id goes in 'store_id'",
    'parent': "the parent task's id goes in 'parent_task_id'",
}


class TaskCreate(BaseModel):
    # A task created with its brief under an invented key ("prompt")
    # used to run on its title alone: Pydantic's default drops unknown
    # fields silently, and nothing downstream can tell. Refused here,
    # named, so the caller fixes it in one round.
    model_config = ConfigDict(extra='forbid')

    store_id: str | None = None
    parent_task_id: str | None = None
    # Optional: a blank title is derived from the description and then
    # upgraded by the AI (app/task_title.py) — the create dialog is a
    # single prompt box. One of title / description is required.
    title: SafeStr | None = None
    description: SafeStr | None = None
    platform: str | None = None
    country: str | None = None
    plan_mode: bool | None = None
    profile_id: str | None = None
    schedule_id: str | None = None
    # When true, create the task PENDING but do NOT auto-start it — the
    # client uploads attachments into the workspace first, then POSTs
    # /start, so the files are present before the agent reads its prompt.
    defer_start: bool = False

    @model_validator(mode='before')
    @classmethod
    def _refuse_unknown_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            unknown = [k for k in data if k not in cls.model_fields]
            if unknown:
                raise ValueError(unknown_task_field(unknown))
        return data


def field_hint(name: str) -> str | None:
    """Where the content an unknown field *name* carried belongs, if known."""
    return _FIELD_HINTS.get(name)


def unknown_task_field(unknown: list[str]) -> str:
    """The refusal an unknown ``POST /api/tasks`` field gets: name the
    field, and where the thing it probably carried belongs. The
    fallback lists the schema's own fields — read from the model, so a
    field added to :class:`TaskCreate` shows up without this text
    being touched.
    """
    first = unknown[0]
    hint = _FIELD_HINTS.get(first)
    if hint is None:
        hint = "a task's fields are " + ', '.join(
            sorted(TaskCreate.model_fields)
        )
    return f'unknown field {first!r}; {hint}'


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    parent_task_id: str | None = None
    store_id: str | None
    # The store's name, so a caller sees which store the task is on
    # without resolving store_id (create_task's result echoes it).
    store: str | None = None
    schedule_id: str | None = None
    title: str
    description: str | None
    platform: str | None
    country: str | None
    status: str
    plan: str | None
    plan_history: str | None = None
    result: str | None
    # Retained even when refused, so the UI can show the best attempt
    # while a run is still converging. See app/task_outcome.py.
    submitted_result: str | None = None
    review_gaps: str | None = None
    submission_count: int = 0
    todos: str | None
    error: str | None
    error_category: str | None = None
    wait_condition: str | None = None
    batch_id: str | None = None
    plan_mode: bool
    # True for creation-time planning tasks owned by a Schedule. The
    # frontend uses this to show the plan-approve button on a Task
    # that has a schedule_id set (normally auto-approved fires).
    is_plan_only: bool = False
    ai_profile_id: str | None
    session_id: str | None = None
    # Live usage meter (app/task_usage.py). Pushed during a run as the
    # ``task_usage`` SSE event with the same field names.
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    context_tokens: int | None = None
    context_window: int | None = None
    usage_model: str | None = None
    cost_basis: str | None = None
    num_turns: int | None = None
    started_at: str | None
    # When the plan on this row was approved (null: it waits for review).
    plan_approved_at: str | None = None
    completed_at: str | None
    created_by_name: str | None = None
    created_at: str
    updated_at: str


class WaitingTaskItem(BaseModel):
    """A task that moves on only when a person acts (the top banner).

    ``kind``: ``question`` = the agent asked something (live or parked),
    ``reply`` = any other wait only a person's message ends, ``plan`` =
    a plan-mode task's plan waiting for review.
    """

    task_id: str
    title: str
    store_id: str | None = None
    kind: str
    since: str | None = None
    deadline: str | None = None


class TaskAttentionResponse(BaseModel):
    """Payload for GET /api/tasks/attention, oldest wait first."""

    waiting_tasks: list[WaitingTaskItem] = []
