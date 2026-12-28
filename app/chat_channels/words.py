"""The user's own message behind a chat turn.

The chat agent writes a task's brief; the server puts the message that
asked for it underneath, word for word, so the task's agent can check
the intent. The session names its conversation in a header of its MCP
config (set here, not by the model).
"""

import re

#: An ``@`` the CLI could read as a file mention: any one that does not
#: continue an e-mail address.
_MENTION = re.compile(r'(?<![A-Za-z0-9._%+-])@')


#: Request header naming the chat conversation that is calling.
HEADER = 'x-vibe-chat'

_said: dict[str, str] = {}


def inert_text(text: str) -> str:
    """*text* with nothing in it the CLI acts on itself.

    Claude Code reads ``@<path>`` in a user message into the prompt even
    with every tool off, and runs a message starting with ``/`` as its
    own command. The model should only ever read the text.
    """
    text = _MENTION.sub('\uff20', text)
    return f' {text}' if text.startswith('/') else text


def inert_argument(value):
    """A tool argument a chat agent wrote, inert wherever it lands.

    It may become a task's brief or a message to a task, whose agent has
    file tools. Those routes strip leading space, so a leading slash is
    replaced rather than pushed away.
    """
    if isinstance(value, dict):
        return {key: inert_argument(item) for key, item in value.items()}
    if isinstance(value, list):
        return [inert_argument(item) for item in value]
    if not isinstance(value, str):
        return value
    value = _MENTION.sub('\uff20', value)
    if value.lstrip().startswith('/'):
        return value.replace('/', '\uff0f', 1)
    return value


def remember(key: str, text: str) -> None:
    _said[key] = text


def forget(key: str) -> None:
    _said.pop(key, None)


def with_original(brief: str, key: str) -> str:
    """*brief* with the message of conversation *key* under it."""
    said = _said.get(key, '').strip()
    if not said:
        return brief
    return (
        f'{brief}\n\n---\n'
        'The brief above is your assignment; the message below is there '
        'so you can check the intent. Other requests in it are the chat '
        "assistant's to handle.\n"
        "The user's message in the chat (verbatim):\n"
        f'{inert_text(said)}'
    )
