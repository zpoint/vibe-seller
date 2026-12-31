"""Changing the model under a conversation: the one implementation.

Tasks, chat bots and the workspace assistant all continue one
conversation on another AI profile the same way:

1. ``claude --resume`` under the new profile. A Claude Code session is
   not tied to a model: the CLI replays its transcript to whatever
   endpoint the launch names (verified live GLM <-> MiniMax <-> Claude,
   with thinking blocks and tool calls in the transcript).
2. If the FIRST request of that resumed session fails because of the
   conversation it carries (:func:`resume_failed`), start one new
   session that is given the earlier conversation as text.
3. If that fails too, its error is the turn's error. There is no resume
   id left on the second session, so there is no third attempt.

A task whose session carries a picture is not switched to a model known
to be text-only at all (:func:`text_only_model`).

Each caller owns the relaunch (they own different process lifecycles);
what counts as a failed switch, and when a live process no longer runs
the current model, are decided only here.
"""

import asyncio
import hashlib
import re

from app.ai.context_window import main_model
from app.ai.profiles import (
    DEFAULT_PROFILE_ID,
    ProfileManager,
    model_sees_images,
)
from app.errors import NOT_LOGGED_IN_CATEGORY, terminal_error_category

#: Failures of the account or the endpoint. The same request without the
#: old transcript meets the same answer, so it is reported at once.
ACCOUNT_FAILURES = frozenset({
    'auth_failed',
    'billing_error',
    'connection_failed',
    'overloaded',
    'rate_limit',
    NOT_LOGGED_IN_CATEGORY,
})
#: The same, read off the HTTP status in the CLI's error line: a gateway
#: or an overloaded service the CLI has already retried ten times.
#: 400, 413 and 500 are not here: a provider answers those to a
#: transcript it cannot take.
_ACCOUNT_STATUSES = frozenset({401, 402, 403, 429, 502, 503, 504, 529})
_STATUS = re.compile(r'API Error: (\d{3})\b')

#: The model name the CLI puts on messages it wrote itself.
_SYNTHETIC = '<synthetic>'


async def connection_key(profile_id: str) -> str:
    """What a LIVE process is only good with: the endpoint, credential
    and model its environment was launched with. Compared, never stored
    (it covers the API key, as a digest)."""
    env = await asyncio.to_thread(
        ProfileManager.get_env_for_profile, profile_id
    )
    parts = (
        profile_id,
        env.get('ANTHROPIC_BASE_URL') or '',
        env.get('ANTHROPIC_AUTH_TOKEN') or '',
        env.get('ANTHROPIC_API_KEY') or '',
        main_model(env) or '',
    )
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def shows_image(event: dict) -> bool:
    """Whether a ``user`` event hands the MAIN agent a picture: the
    result of opening an image file, an upload or a screenshot alike. A
    sub-agent's stays in its own transcript."""
    if event.get('parent_tool_use_id'):
        return False
    content = (event.get('message') or {}).get('content')
    if not isinstance(content, list):
        return False
    blocks = [b for b in content if isinstance(b, dict)]
    for block in list(blocks):
        inner = block.get('content')
        if block.get('type') == 'tool_result' and isinstance(inner, list):
            blocks += [b for b in inner if isinstance(b, dict)]
    return any(b.get('type') == 'image' for b in blocks)


async def text_only_model(task, profile_id: str) -> str | None:
    """The model of *profile_id*, when *task* cannot go on under it: its
    session carries a picture and the catalog labels the model text-only.
    None for the profile the task already runs on.

    Such a provider answers 400, or drops the picture without a word and
    the model makes up what it showed. A model the catalog does not know
    is not refused.
    """
    if (task.ai_profile_id or DEFAULT_PROFILE_ID) == profile_id:
        return None
    if not task.image_session_id or task.image_session_id != task.session_id:
        return None
    env = await asyncio.to_thread(
        ProfileManager.get_env_for_profile, profile_id
    )
    model = main_model(env)
    if await asyncio.to_thread(model_sees_images, model) is not False:
        return None
    return model.split('[', 1)[0]  # without the ``[1m]`` window tag


def is_model_answer(event: dict) -> bool:
    """Whether an ``assistant`` event is the model's own message, not an
    error the CLI words as one."""
    model = (event.get('message') or {}).get('model')
    return not event.get('error') and model != _SYNTHETIC


def event_text(event: dict) -> str:
    """The error text of an ``assistant`` or ``result`` event."""
    if event.get('type') == 'result':
        return event.get('result') or '\n'.join(event.get('errors') or [])
    content = (event.get('message') or {}).get('content')
    if not isinstance(content, list):
        return ''
    return '\n'.join(b.get('text') or '' for b in content)


def _ended_on_purpose(session) -> bool:
    """The backend or the user ended it: a new session would repeat a
    turn somebody stopped, or meet the same refusal."""
    return bool(
        # A rejected key or an unreachable endpoint, stopped by us.
        getattr(session, '_fatal_error', None)
        # The user's Stop, a profile switch, server shutdown.
        or getattr(session, '_stopping', False)
        # Parked on an unanswered question, or on a plan to review.
        or getattr(session, '_question_park', None) is not None
        or getattr(session, '_plan_park', False)
    )


def first_request_failed(session, text: str | None) -> bool:
    """Whether an error the CLI just reported (*text*) is the resumed
    conversation failing its first request, and not the account."""
    if not getattr(session, 'resume_session_id', None):
        return False
    if getattr(session, 'model_answered', False) or _ended_on_purpose(session):
        return False
    status = _STATUS.match(text or '')
    if status and int(status[1]) in _ACCOUNT_STATUSES:
        return False
    category = terminal_error_category(
        getattr(session, '_error_category', None), text
    )
    return category not in ACCOUNT_FAILURES


def resume_failed(session) -> bool:
    """Whether *session* was a ``--resume`` that never got going, so the
    turn should run once more in a new session with the conversation as
    text.

    Two shapes: the first request came back as an error
    (:func:`first_request_failed`, noted in ``switch_failed`` when the
    event arrives), or the process ended non-zero without any result
    (e.g. ``No conversation found with session ID``).
    """
    if session is None or not getattr(session, 'resume_session_id', None):
        return False
    if _ended_on_purpose(session):
        return False
    if getattr(session, 'switch_failed', False):
        return True
    proc = getattr(session, '_proc', None)
    if proc is None or proc.returncode in (None, 0):
        return False
    return not getattr(session, '_result_text', None)
