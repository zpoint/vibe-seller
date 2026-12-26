"""The input contract of the in-task MCP tools: closed schemas.

Every tool's ``inputSchema`` is a closed object
(``additionalProperties: false``), and the server holds a call to it:
an argument the schema does not name is refused, by name, before the
tool runs. A dropped argument used to be silent — observed: an
orchestrator sent a sub-task's whole brief under ``prompt`` and the task
ran on its title alone — so the refusal names every unknown argument and
the accepted ones at once, and one round fixes the call.

Only the top level is closed: the free-form objects some tools take
(``vibe_seller_ads_call``'s ``params`` / ``body``, ``save_skill``'s
``files``) stay open by their own schema.
"""

from app.schemas.task import field_hint


def close_schemas(tools: list[dict]) -> list[dict]:
    """*tools* with each top-level ``inputSchema`` closed to its properties."""
    return [
        {
            **tool,
            'inputSchema': {
                **tool['inputSchema'],
                'additionalProperties': False,
            },
        }
        for tool in tools
    ]


def unknown_args_refusal(tool: dict, arguments: dict) -> str | None:
    """The refusal for arguments *tool*'s schema does not name, or None.

    Names each unknown argument (with where its content belongs, for
    the names an agent reaches for by instinct on
    ``vibe_seller_create_task``) and the arguments the tool takes.
    """
    accepted = tool['inputSchema'].get('properties', {})
    unknown = [k for k in arguments if k not in accepted]
    if not unknown:
        return None
    noun = 'field' if len(unknown) == 1 else 'fields'
    said = f'unknown {noun} ' + ', '.join(repr(k) for k in unknown)
    if tool['name'] == 'vibe_seller_create_task':
        hints = [
            'leave it out: the new task is already your sub-task'
            if k in ('parent', 'parent_task_id')
            else field_hint(k)
            for k in unknown
        ]
        hints = [h for h in hints if h]
        if hints:
            said += f' ({"; ".join(dict.fromkeys(hints))})'
    takes = ', '.join(sorted(accepted)) or 'no arguments'
    return (
        f'{said}. {tool["name"]} takes: {takes}. Nothing ran; call it '
        'again with only those arguments.'
    )
