"""Abstract interface for AI agent backends.

MVP: ClaudeCodeBackend (wraps claude CLI via subprocess)
Future: OwnAgentRuntime (calls LLM APIs directly with custom tool/memory system)

Design rationale (see DESIGN.md "AI Agent Architecture"):
- CLI Wrapper (MVP): Simple, leverages existing CLI tool capabilities
- Own Agent Runtime (long-term): Full control over memory/tool loading, provider-swappable
- Direct API Calls (legacy): No context, no memory, not extensible

Key Principle: ALL LLM interactions route through the agent system, never call APIs
directly. This ensures the agent loads workspace memory before every interaction.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Coroutine
from typing import Any


class AIAgentBackend(ABC):
    """Abstract interface for AI agent backends."""

    @abstractmethod
    async def run(
        self,
        task_id: str,
        prompt: str,
        system_extra: str = '',
        mode: str = 'execute',
        profile_id: str = 'default',
        message_history: list[dict] | None = None,
        no_store: bool = False,
        resume: bool = False,
        auto_approve_plan: bool = False,
        store_slug: str | None = None,
        on_start: (Callable[[], Coroutine[Any, Any, bool]] | None) = None,
    ) -> bool:
        """Start an agent run for a task.

        Args:
            task_id: Unique identifier for the task
            prompt: The user prompt / task description
            system_extra: Additional system prompt context
            mode: "execute", "plan_then_execute", or "auto"
            profile_id: AI profile environment to use
            message_history: Prior conversation for context
            no_store: True if task has no associated store
            resume: Resume previous CLI session if available
            auto_approve_plan: If True, auto-approve plan
                (scheduled tasks); if False, wait for user
            store_slug: Store slug for browser-use CLI isolation
            on_start: Optional async callback invoked after the
                concurrency semaphore is acquired but before the
                agent session launches. Return False to abort.

        Returns:
            True if started successfully, False if already running
        """
        ...

    @abstractmethod
    async def stop(self, task_id: str) -> bool:
        """Stop a running agent. Returns False if not running."""
        ...

    @abstractmethod
    async def submit_answer(
        self, task_id: str, request_id: str, answers: dict
    ) -> bool:
        """Submit an answer for a pending question. Returns False if no session."""
        ...

    @abstractmethod
    async def send_message(self, task_id: str, message: str) -> bool:
        """Send a user message to a running agent.

        Returns False if no session is running.
        """
        ...

    @abstractmethod
    async def approve_plan(self, task_id: str) -> bool:
        """Approve a pending plan. Returns False if no session."""
        ...

    @abstractmethod
    async def reject_plan(self, task_id: str, feedback: str = '') -> bool:
        """Reject a pending plan. Returns False if no session."""
        ...

    @abstractmethod
    def is_running(self, task_id: str) -> bool:
        """Check if an agent is currently running for a task."""
        ...

    def get_session(self, task_id: str):
        """The task's live session, if the backend keeps one."""
        return None

    def set_auto_approve_plan(self, task_id: str, value: bool) -> None:
        """Apply a task's switched mode to its live session.

        A session's ``auto_approve_plan`` is set at launch, but the user
        can switch Auto/Review while it runs; its next ExitPlanMode must
        follow the switch, not the mode it was launched in.
        """
        session = self.get_session(task_id)
        if session is not None:
            session.auto_approve_plan = value

    def note_recorded_result(
        self, task_id: str, text: str, files: list[dict] | None = None
    ) -> None:
        """The agent recorded *text* as its current turn's deliverable.

        That turn's result message then carries it, so each turn keeps
        its own full answer in the transcript; ``task.result`` holds
        only the latest one. *files* (``app/turn_files.py`` entries)
        become the turn's ``files`` row, right after its result.
        Backends whose sessions keep no turns ignore it.
        """
        note = getattr(self.get_session(task_id), 'note_recorded_result', None)
        if note is not None:
            note(text, files or [])

    async def wait_question_park_settled(
        self, task_id: str, request_id: str, timeout_s: float = 60
    ) -> bool:
        """Wait for a timed-out question's WAITING park to be written.

        Backends that never park a question have nothing to wait for.
        """
        return False

    def is_process_alive(self, task_id: str) -> bool:
        """True while the task's agent worker has not exited.

        Distinct from ``is_running``: a worker past its turn
        terminator (stdin closed, stop in progress) is NOT running
        but its process may still be exiting. The stall reaper uses
        this to decide who owns "the request is dead" — a live,
        input-capable agent is given its full stream-silence bound;
        everything else is reaped on the flat threshold. Backends
        without a real subprocess default to False (dead), which
        preserves the flat rule for them.
        """
        return False
