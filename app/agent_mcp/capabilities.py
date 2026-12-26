"""What a client of ``/api/mcp`` can do, and the text that follows.

The endpoint speaks to two kinds of client: an external agent (its own
shell, file tools, browser and a task-waiting loop) and the chat bot's
dispatch session (none of them; Vibe Seller watches the tasks it
starts and reports into the chat). Every DOMAIN fact — what a task is,
when to pass ``store_id``, how plans and schedules work — is written
ONCE in the shared instructions and tool descriptions. Only the
sentence that depends on what the client can do is a small fragment,
chosen here or beside its tool by a capability flag and composed into
the same text. ``tool_definitions`` and ``instructions`` evaluate the
composition for a capability set, so the two audiences cannot drift
apart.
"""

from dataclasses import dataclass

from app.telemetry_via import CHAT_BOT, current_via


@dataclass(frozen=True)
class Capabilities:
    """What the client on the other end can do.

    The defaults describe an external agent — the full MCP client.
    """

    #: Has ``wait_task``: can stay in its own loop while a task runs.
    #: Without it, Vibe Seller watches the tasks the client starts or
    #: steers and reports progress, questions and the result itself.
    waits: bool = True
    #: Has a shell and local file tools: can run a ``save_to_disk``
    #: command, PUT a file to ``upload_file``'s URL, read a downloaded
    #: PDF.
    shell: bool = True
    #: Has the ``browser`` tool: opens a store's own browser.
    browser: bool = True
    #: A self-directed agent: calls ``get_started`` first before store
    #: work, sets Vibe Seller up (integrations, Ads API) and
    #: administers stores itself. A chat dispatcher only asks when it
    #: needs to know and points the user at Vibe Seller's pages.
    self_directed: bool = True
    #: Has the schedule-admin tools (``review_schedule_plan``,
    #: ``update_schedule``): decides or edits a review schedule's plan.
    schedule_admin: bool = True
    #: Has ``image_request``: sees and resolves an image proposal.
    images: bool = True
    #: Has ``get_attention``: lists what waits for a human.
    attention: bool = True
    #: ``retry_task`` calls wait for the user to confirm on a card.
    retry_confirms: bool = False
    #: Files the user sends are staged by the server and listed in a
    #: notice with their ``upload_id`` — no ``upload_file`` PUT.
    staged_uploads: bool = False
    #: The tools the client's session may call; None for all of them.
    #: ``next_actions`` in a result names only these.
    tools: frozenset[str] | None = None

    def usable(self, actions: list[str]) -> list[str]:
        """*actions* the client can take."""
        if self.tools is None:
            return actions
        return [a for a in actions if a in self.tools]


#: An external agent (Codex, Claude Code, ...) on the full MCP toolset.
EXTERNAL = Capabilities()

#: The chat only dispatches: it finds stores and tasks, starts and steers
#: them, reads their summaries, and creates or runs schedules. Everything
#: else (logs, files, settings, integrations) belongs to the tasks and
#: the web UI. No ``retry_task`` without the user's confirmation, and no
#: ``guide``: the playbooks are written for an external agent's own loop
#: (a shell, ``wait_task``, setting Vibe Seller up); a dispatcher's rules
#: live in its prompt and the tool descriptions.
CHAT_TOOLS = frozenset({
    'answer_question',
    'create_schedule',
    'create_task',
    'get_pending_questions',
    'get_started',
    'get_task',
    'list_schedules',
    'list_stores',
    'list_tasks',
    'retry_task',
    'review_plan',
    'run_schedule',
    'send_message',
    'stop_task',
    'task_files',
})

#: The chat bot's restricted dispatch session (``ChatAgentSession``).
CHAT = Capabilities(
    tools=CHAT_TOOLS,
    waits=False,
    shell=False,
    browser=False,
    self_directed=False,
    schedule_admin=False,
    images=False,
    attention=False,
    retry_confirms=True,
    staged_uploads=True,
)


def capabilities_for_via(via: str) -> Capabilities:
    """The capability set of a request on *via*."""
    return CHAT if via == CHAT_BOT else EXTERNAL


def current_capabilities() -> Capabilities:
    """The capability set of the request being served."""
    return capabilities_for_via(current_via())
