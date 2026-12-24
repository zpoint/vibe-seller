"""The model connection's network path, expressed for one launch.

Claude Code takes its HTTP proxy from the ``*_proxy`` env vars — from
the env we spawn it with, and again from the ``env`` block of
``~/.claude/settings.json``, which it applies on top — and it honors
``ALL_PROXY``/``all_proxy`` as well (proven live: a dead ``ALL_PROXY``
with the four classic keys stripped still killed every model call,
the S3 follow-up). It never reads the OS proxy.

``app/ai/model_path.py`` decides which path the model endpoint is
reached on (proxy or direct, by probing); this module lands that
decision on one launch:

- proxy chosen ⇒ every proxy var in the spawn env AND in the launch
  ``--settings`` ``env`` block (which outranks the user's settings
  file) names that proxy;
- direct chosen ⇒ the model host is APPENDED to
  ``NO_PROXY``/``no_proxy`` in both places — a per-host entry outranks
  a proxy set in the user settings file, so no empty-string blanks are
  written (proven live). Only a proxy whose port refuses leaves the
  env, so the agent's other traffic (web fetches, its own installs)
  keeps its path;
- no path answered ⇒ today's behaviour: a proxy whose port refuses
  connections is stripped from the env (all six keys now) and blanked
  in the launch settings, and the task is told.

Neither the user's own files nor their env is ever edited.
"""

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from app.ai import model_path
from app.ai.claude_backend_utils import system_prompt_file
from app.ai.model_path import (
    REACHED_RANK,
    AgentProxy,
    ModelPathDecision,
    class_rank,
    decide_model_path_async,
    model_path_candidates,
    resolve_agent_proxy,  # noqa: F401 — moved here from this module
    user_settings_env,
)
from app.ai.profile_validation import effective_base_url
from app.system_proxy import PROXY_VARS

logger = logging.getLogger(__name__)

_DEFAULT_PORTS = {'http': 80, 'https': 443}
# Long enough for Windows, which retries a SYN to a closed loopback port
# for ~2s before reporting it refused. A live proxy answers at once, so
# only a dead or unreachable one costs this wait.
_PROBE_TIMEOUT_S = 5.0


async def proxy_refuses(url: str) -> bool:
    """True only when the proxy's port actively refuses a connection.

    A timeout or DNS failure is not proof the proxy is dead (a slow
    corporate proxy), so those count as usable.
    """
    parts = urlsplit(url if '://' in url else f'http://{url}')
    host = parts.hostname
    if not host:
        return False
    try:
        port = parts.port or _DEFAULT_PORTS.get(parts.scheme, 80)
    except ValueError:
        return False
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), _PROBE_TIMEOUT_S
        )
    except ConnectionRefusedError:
        return True
    except (TimeoutError, OSError):
        return False
    writer.close()
    return False


def dead_proxy_notice(proxy: AgentProxy) -> str:
    return (
        f'Proxy {proxy.display()} ({proxy.key}, from {proxy.source}) refuses '
        'connections, so the agent connects directly instead. Start '
        'that proxy, or remove the setting if you no longer use it.'
    )


def override_file(task_id: str, task_dir: Path | None) -> Path:
    """The ``--settings`` file, beside the session's system prompt."""
    return system_prompt_file(task_id, task_dir).with_suffix('.proxy.json')


def launch_settings() -> dict:
    """The backend-owned settings EVERY agent launch carries.

    The backend's hooks (``claude_backend_hooks``) are the ONE
    permission authority for agent sessions. Claude Code's own
    auto-mode classifier is a second authority we do not control: with
    any non-Anthropic provider it cannot produce a verdict in plan
    mode, and the CLI stops the session after a handful of tool calls
    (``auto_mode_stop_no_check_in_session``) — planning dies mid-run.
    ``disableAutoMode`` turns that classifier off in the current CLI;
    ``useAutoModeDuringPlan`` does the same for the older binary.

    ``skipWebFetchPreflight`` is always on: Claude Code's WebFetch
    first asks api.anthropic.com whether each hostname is safe to
    fetch (``/api/web/domain_info``), which fails on any network that
    cannot reach Anthropic, making every WebFetch call fail. It is a
    Claude Code setting, not an environment variable, so it lives
    here in the ``--settings`` payload and never in a profile's env
    table; the user has no toggle for it.

    A FRESH dict every call: callers merge per-launch extras (the
    model-path landing below) into it and must never share one.
    """
    return {
        'disableAutoMode': 'disable',
        'useAutoModeDuringPlan': False,
        'skipWebFetchPreflight': True,
    }


def launch_settings_file(
    task_id: str, task_dir: Path | None, settings: dict
) -> Path:
    """Write the launch's ONE ``--settings`` payload; return its path.

    One file per launch, one ``--settings`` flag: the CLI is handed no
    competing overrides (which of two ``--settings`` it honours is not
    something this backend should ever depend on).
    """
    path = override_file(task_id, task_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings), encoding='utf-8')
    return path


def _no_proxy_entries(env: dict[str, str], user_settings: bool) -> list[str]:
    """The ``NO_PROXY`` entries a launch with *env* would run with —
    from the env and the user settings file it loads."""
    merged = {**env, **user_settings_env(env, user_settings)}
    raw = merged.get('no_proxy') or merged.get('NO_PROXY') or ''
    return [p.strip() for p in raw.split(',') if p.strip()]


def _write_no_proxy(
    env: dict[str, str], settings_env: dict[str, str], entries: list[str]
) -> None:
    """One ``NO_PROXY`` list, in both places the CLI reads it."""
    value = ','.join(dict.fromkeys(entries))
    for target in (env, settings_env):
        target['NO_PROXY'] = value
        target['no_proxy'] = value


def _land_proxy(
    env: dict[str, str],
    settings_env: dict[str, str],
    proxy: str,
    host: str,
    user_settings: bool,
) -> None:
    """Every proxy var names *proxy*, in env and launch settings."""
    for key in PROXY_VARS:
        env[key] = proxy
        settings_env[key] = proxy
    # A '*' or model-host entry would make the CLI bypass the chosen
    # proxy; every other entry the user had is kept.
    keep = [
        e
        for e in _no_proxy_entries(env, user_settings)
        if e != '*' and e != host
    ]
    _write_no_proxy(env, settings_env, keep)


def _land_direct(
    env: dict[str, str],
    settings_env: dict[str, str],
    host: str,
    user_settings: bool,
    drop: set[str] | None,
) -> None:
    """The model host is named in ``NO_PROXY`` (appended, never ``*``,
    never an empty-string blank — a per-host entry outranks a
    user-settings proxy). Only the proxy vars naming a URL in *drop*
    leave the env (None = all of them): the agent's other traffic
    (web fetches, git, installs) keeps a proxy that works."""
    for key in PROXY_VARS:
        if drop is None or env.get(key) in drop:
            env.pop(key, None)
    entries = _no_proxy_entries(env, user_settings)
    _write_no_proxy(env, settings_env, [*entries, host])


async def _strip_refusing(
    env: dict[str, str],
    settings_env: dict[str, str],
    user_settings: bool,
) -> str | None:
    """The pre-decision rule (#168): a proxy whose port refuses a TCP
    connection fails every request, so it is dropped from the env and
    blanked in the launch settings — every key now (``ALL_PROXY``
    included; the four-key strip was the S3 bug)."""
    proxy = resolve_agent_proxy(env, user_settings)
    if proxy is None or not await proxy_refuses(proxy.url):
        logger.warning(
            'no network path answered the model endpoint probe; '
            'keeping the launch environment as it is'
        )
        return None
    for key in PROXY_VARS:
        env.pop(key, None)
        settings_env[key] = ''
    notice = dead_proxy_notice(proxy)
    logger.warning('%s', notice)
    return notice


async def _tell(
    notice: str,
    task_id: str,
    notify: Callable[[str, str], Awaitable[None]] | None,
) -> None:
    logger.info('task %s: %s', task_id, notice)
    if notify is not None:
        await notify('system', notice)


async def apply_model_path(
    env: dict[str, str],
    task_id: str,
    settings: dict,
    notify: Callable[[str, str], Awaitable[None]] | None = None,
    user_settings: bool = True,
) -> ModelPathDecision | None:
    """Land the model-path decision (``app/ai/model_path``) on a launch.

    Decides the path for the endpoint this launch's profile talks to,
    then expresses it in the spawn *env* and the launch's ONE
    ``--settings`` payload (see :func:`launch_settings`) — which
    outranks every settings file claude loads, so a lower-ranked proxy
    can never step in. The CALLER writes the file and passes a single
    ``--settings``; this function never touches *cmd*. A working path
    is applied silently (``model_path`` logs it); *notify* (role,
    text) is called only for a dead proxy. Returns the
    decision, or None when there was nothing to decide (no proxy
    anywhere and the decision not switched off — the CLI is already
    going direct, and no probe is made).
    """
    candidates = await asyncio.to_thread(
        model_path_candidates, env, user_settings
    )
    if not candidates and not model_path.proxy_off(env):
        return None
    base_url = effective_base_url(env)
    decision = await decide_model_path_async(
        base_url, env, user_settings=user_settings, direct_first=True
    )
    host = urlsplit(base_url).hostname or base_url
    settings_env = settings.setdefault('env', {})

    if not decision.usable and not decision.forced:
        # No path answered: drop a proxy that refuses connections. The
        # ONLY case that tells the task — the user has something to fix.
        notice = await _strip_refusing(env, settings_env, user_settings)
        if notice is not None:
            await _tell(notice, task_id, notify)
    elif decision.proxy is not None:
        _land_proxy(env, settings_env, decision.proxy, host, user_settings)
    else:
        # The off switch drops every proxy; a probed decision only the
        # proxies whose port refuses. One that is running but did not
        # answer for the model host may carry everything else.
        dead = None
        if not decision.forced:
            dead = {
                a.proxy
                for a in decision.answers
                if a.proxy and a.status is None and await proxy_refuses(a.proxy)
            }
        _land_direct(env, settings_env, host, user_settings, dead)
        if dead and class_rank(decision.status) > REACHED_RANK:
            # Direct does not work and the proxy that would have is
            # not running: the user can fix that.
            own = next(c for c in candidates if c.url in dead)
            await _tell(dead_proxy_notice(own), task_id, notify)
    return decision
