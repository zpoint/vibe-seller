"""The tool registry: what a tool IS, and how the set is served.

Split out of ``tools.py`` when that module passed the repo's 800-line
limit. The registry is the only thing the endpoint's dispatcher needs
(``find_tool`` / ``tool_definitions``); the tool implementations live
in ``tools_tasks.py`` and ``tools_workspace.py`` and register here at
import time via the :func:`tool` decorator.
"""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from app.agent_mcp.capabilities import EXTERNAL, Capabilities

if TYPE_CHECKING:
    from app.agent_mcp.support import McpContext


def capability_schema(factory: Callable[[Capabilities], dict]):
    """Mark a schema factory that composes its argument text for a
    client's capabilities: evaluated with the :class:`Capabilities` on
    every access, like the shared registry-backed schemas."""
    factory.takes_capabilities = True
    return factory


class ToolDef:
    """One MCP tool: its wire schema and the handler behind it.

    A schema factory is evaluated on every access so registry-backed
    choices cannot freeze at module import, before plugins are loaded.

    ``annotations`` are the MCP tool annotations (``readOnlyHint``,
    ``destructiveHint`` …). They are declared, not inferred: a client
    keys real behavior off them (Codex's ``writes`` approval mode
    prompts for any tool not marked read-only; Hermes only replays a
    call after a session expiry when the tool carries
    ``readOnlyHint``), so a hint is set ONLY where every action of the
    tool is truly that — when in doubt, leave it off and let the
    description say what the tool does.
    """

    def __init__(
        self,
        name: str,
        description: str | Callable[[Capabilities], str],
        input_schema: dict | Callable[[], dict],
        handler: Callable[['McpContext', dict], Awaitable[Any]],
        annotations: dict | None = None,
        retired_args: dict[str, str] | None = None,
        renamed_args: dict[str, str] | None = None,
        retired_actions: dict[str, str] | None = None,
    ):
        self.name = name
        self._description = description
        self._input_schema = input_schema
        self.handler = handler
        self.annotations = annotations or {}
        # Argument names this tool ONCE served and no longer does,
        # each mapped to the note that replaces it (``{name: note}``).
        # The dispatcher DROPS a retired argument and answers its note
        # in ``notes`` instead of rejecting the call: clients cache
        # schemas and keep sending arguments they learned from an
        # older release (``get_task_log``'s ``messages_limit``), and a
        # refusal there taught them nothing. The external MCP schema
        # is a public interface — a removed argument is accepted for
        # one release cycle, never silently ignored without a note.
        self.retired_args = dict(retired_args or {})
        # Argument names an older release served under another name
        # (``{old: new}``). The dispatcher moves the value to the new
        # name and says so in ``notes``: the call keeps working for
        # one release while the client learns the current name.
        self.renamed_args = dict(renamed_args or {})
        # ``action`` values an older release served and the schema no
        # longer advertises (``{action: note}``). The dispatcher still
        # accepts them, with the note, for one release — the handler
        # answers them through the tool that owns that work now.
        self.retired_actions = dict(retired_actions or {})

    @property
    def description(self) -> str:
        """The text served to an external agent (the full client)."""
        return self.description_for(EXTERNAL)

    def description_for(self, caps: Capabilities) -> str:
        """The text served to a client with *caps*: the shared
        description, or the shared text composed with the capability
        fragments."""
        if callable(self._description):
            return self._description(caps)
        return self._description

    @property
    def input_schema(self) -> dict:
        return self.schema_for(EXTERNAL)

    def schema_for(self, caps: Capabilities) -> dict:
        if callable(self._input_schema):
            if getattr(self._input_schema, 'takes_capabilities', False):
                return self._input_schema(caps)
            return self._input_schema()
        return self._input_schema


TOOLS: list[ToolDef] = []
_TOOLS_BY_NAME: dict[str, ToolDef] = {}


def tool(
    name: str,
    description: str | Callable[[Capabilities], str],
    input_schema: dict | Callable[[], dict],
    annotations: dict | None = None,
    retired_args: dict[str, str] | None = None,
    renamed_args: dict[str, str] | None = None,
    retired_actions: dict[str, str] | None = None,
):
    """Register a tool: name, description and JSON Schema for its args.

    The decorator runs at import time, so importing a tool module is
    what makes its tools appear in ``tools/list`` — ``tools.py`` is the
    assembly point that imports them all. A callable schema stays lazy
    until a schema is served or a call is validated. ``annotations``
    (optional) carries the MCP tool hints; see :class:`ToolDef`.
    ``retired_args`` (optional) names arguments an older release
    served; the dispatcher drops them and says so in ``notes``.
    ``renamed_args`` (optional, ``{old: new}``) and ``retired_actions``
    (optional, ``{action: note}``) keep an older release's argument
    names and actions working, with a note — see :class:`ToolDef`.
    """

    def decorator(func):
        definition = ToolDef(
            name=name,
            description=description,
            input_schema=input_schema,
            handler=func,
            annotations=annotations,
            retired_args=retired_args,
            renamed_args=renamed_args,
            retired_actions=retired_actions,
        )
        TOOLS.append(definition)
        _TOOLS_BY_NAME[name] = definition
        return func

    return decorator


def schema(
    properties: dict | None = None,
    required: list[str] | None = None,
) -> dict:
    """An object JSON Schema for a tool's arguments.

    ``additionalProperties: false`` is a promise the dispatcher keeps:
    an unknown argument is rejected with the accepted names listed, not
    silently ignored (see ``router._normalise_arguments``).
    """
    return {
        'type': 'object',
        'properties': properties or {},
        'required': required or [],
        'additionalProperties': False,
    }


def tool_definitions(caps: Capabilities = EXTERNAL) -> list[dict]:
    """The ``tools/list`` payload for a client with *caps*, sorted by
    name.

    Registration order is import order, which moves whenever a tool
    moves between modules — not something a client should ever see.
    The serving order is alphabetical so it is stable regardless of
    how the implementations are laid out. Annotations are served only
    when declared: the spec makes them optional, and an empty object
    says nothing a client cannot already see.
    """
    definitions = []
    for definition in sorted(TOOLS, key=lambda d: d.name):
        entry = {
            'name': definition.name,
            'description': definition.description_for(caps),
            'inputSchema': definition.schema_for(caps),
        }
        if definition.annotations:
            entry['annotations'] = definition.annotations
        definitions.append(entry)
    return definitions


def find_tool(name: str) -> ToolDef | None:
    """The tool called *name*, if there is one."""
    return _TOOLS_BY_NAME.get(name)
