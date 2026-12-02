"""Should the UI ask a new user to set up AI first?

One system-wide answer, "yes" by default. It turns to "no" when:

- this machine's Claude Code is logged in — checked ONCE, by a
  one-shot job on the app scheduler at server start (``claude auth
  status --json``;
  any way the CLI accepts counts: claude.ai login, an API key/token in
  the env or ``settings.json`` as cc-switch writes it, Bedrock/Vertex).
  A credential that comes from the ENV is verified with a real
  round-trip first — ``claude auth status`` answers ``loggedIn`` for
  any env key, however bogus, so that flag alone cannot be trusted;
- or any AI other than the built-in Claude has been added (checked on
  each ask: adding a model ends the prompt at once). "Other AI" means
  a profile that routes somewhere the built-in Claude does not: one
  with its own ``ANTHROPIC_BASE_URL``, or native Claude with a key
  that actually looks like Claude's (``sk-ant-``). A provider key
  pasted with no base URL is native Claude with a key that cannot work
  there — exactly the broken first-run profile this gate exists to
  catch — so it does not count (see ``profile_validation`` for the
  shared shape rule).

Until that job has answered, the answer is the default ("yes").
Nothing else: no per-user rule, no cache, no re-probing.
"""

import asyncio
from datetime import datetime
import json
import logging
from zoneinfo import ZoneInfo

from apscheduler.triggers.date import DateTrigger

from app.ai.claude_backend_utils import resolve_claude_binary
from app.ai.profile_validation import (
    NATIVE_CLAUDE_BASE_URL,
    effective_base_url,
    has_anthropic_key_shape,
    verify_key_via_models,
)
from app.ai.profiles import DEFAULT_PROFILE_ID, ProfileManager
from app.env_options import Options
from app.utils.timezone import get_server_timezone
from app.workspace.manager import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 10.0

_claude_logged_in = False


async def _env_key_works(env: dict) -> bool | None:
    """Does the env's own credential actually authenticate?

    ``True``/``False`` from the endpoint's verdict (a model-free
    ``GET /v1/models`` against the env's effective base URL — the same
    network path the agent takes); ``None`` when there is nothing
    server-visible to probe or the endpoint could not answer, in which
    case the caller keeps the CLI's own answer.
    """
    if not any(
        (env.get(k) or '').strip()
        for k in ('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY')
    ):
        return None
    result = await verify_key_via_models(effective_base_url(env), env)
    if result.ok:
        return True
    if result.code == 'auth':
        return False
    return None


async def _cli_logged_in() -> bool:
    """``loggedIn`` from ``claude auth status --json`` with the default
    profile's spawn env. It exits 1 when logged out, so the JSON is the
    verdict, not the exit code. Anything unexpected is "no". The output
    names the account: only the flag leaves this function.

    The flag alone is not trusted for env-derived credentials
    (``authMethod`` ``api_key``/``oauth_token``): the CLI reports
    ``loggedIn`` for ANY env key, however bogus, without a network
    call — so a server-visible key is verified for real, and only a
    rejection overturns the answer (an unreachable endpoint must not
    become a new way to nag a working setup). A ``claude.ai`` OAuth
    login, and keys the CLI keeps in its own ``settings.json``
    (cc-switch), are trusted as before.
    """
    binary = resolve_claude_binary()
    env = await asyncio.to_thread(
        ProfileManager.get_env_for_profile, DEFAULT_PROFILE_ID
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            'auth',
            'status',
            '--json',
            env=env,
            cwd=str(VIBE_SELLER_DIR),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as e:
        logger.info('AI setup check: cannot run %s (%s)', binary, e)
        return False
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(), timeout=PROBE_TIMEOUT_S
        )
    except TimeoutError:
        logger.info('AI setup check: claude auth status timed out')
        return False
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    try:
        data = json.loads(out.decode('utf-8', errors='replace'))
    except ValueError:
        return False
    if not (isinstance(data, dict) and data.get('loggedIn') is True):
        return False
    if data.get('authMethod') in ('api_key', 'oauth_token'):
        works = await _env_key_works(env)
        if works is False:
            logger.info(
                'AI setup check: env credential rejected by its endpoint'
            )
            return False
    return True


async def run_startup_check() -> None:
    """The one Claude Code check (a scheduler job, run once at start)."""
    global _claude_logged_in
    _claude_logged_in = await _cli_logged_in()
    logger.info('AI setup check: Claude Code logged in = %s', _claude_logged_in)


def register_ai_setup_check(scheduler) -> None:
    """Run :func:`run_startup_check` once, right after the scheduler
    starts — in the background, never blocking server start."""
    scheduler.add_job(
        run_startup_check,
        DateTrigger(run_date=datetime.now(ZoneInfo(get_server_timezone()))),
        id='ai_setup_check',
        replace_existing=True,
        max_instances=1,
        # Registered as "now": run it even if the scheduler gets to it
        # late (busy boot), never drop it as a misfire.
        misfire_grace_time=None,
    )


def _counts_as_other_ai(profile: dict) -> bool:
    """A profile that routes AI somewhere the built-in Claude does not.

    Deterministic, network-free: either it declares its own endpoint
    (``ANTHROPIC_BASE_URL``), or it is native Claude with a credential
    that actually looks like Claude's. A provider key pasted with no
    base URL is native Claude with a key that cannot work there — it
    must not end the set-up-AI prompt (that was the field bug: the
    prompt vanished, the first task failed ``auth_failed``).
    """
    env = profile.get('env') or {}
    if (env.get('ANTHROPIC_BASE_URL') or '').strip():
        return True
    if effective_base_url(env) != NATIVE_CLAUDE_BASE_URL:
        # A key-only profile on a machine whose env points the CLI at a
        # relay: the key belongs to the relay (its shape says nothing),
        # and the save probe already accepted it there.
        return any(
            (env.get(k) or '').strip()
            for k in ('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY')
        )
    return has_anthropic_key_shape(env)


def _other_ai_configured() -> bool:
    return any(_counts_as_other_ai(p) for p in ProfileManager.list_profiles())


async def ai_ready() -> bool:
    """False means: show the set-up-AI prompt."""
    if Options.MOCK_CLI.get():
        return True  # test mode: tasks run a mock CLI
    if await asyncio.to_thread(_other_ai_configured):
        return True
    return _claude_logged_in


def reset() -> None:
    """Tests only."""
    global _claude_logged_in
    _claude_logged_in = False
