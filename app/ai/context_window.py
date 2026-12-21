"""The context window a non-Claude profile must carry, and its upgrade.

**Claude Code sizes auto-compact only for models it knows.** For any
other model name it assumes a window, and the two env vars below are
the only way to correct it (measured on CLI 2.1.318 and 2.1.337):

- a bare name (``qwen3.8-max``, ``auto``) is held to 200K unless
  ``CLAUDE_CODE_MAX_CONTEXT_TOKENS`` raises it — it compacts, early;
- a ``[1m]`` name (``MiniMax-M3.1-Flash[1m]``) is **never compacted**
  unless ``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` is set: the session grows
  until the provider refuses it (``context window exceeds limit``)
  and the task dies.

The compact line is ``min(context, auto-compact window) - 20K``. So
every non-Claude profile carries ``CLAUDE_CODE_AUTO_COMPACT_WINDOW``
(required on save, filled at upgrade), and
``CLAUDE_CODE_MAX_CONTEXT_TOKENS`` is filled to the same value only
when every model the profile names is known to hold it — the variable
applies to every tier at once, and a smaller tier (a 200K haiku model)
must keep Claude Code's own 200K rather than be overrun.

A model's window is the ``window`` of its entry in the models catalog
(``provider_presets.PROVIDER_MODELS``), measured or doc-sourced per
model; a name the catalog does not list but that ends in ``[1m]`` is
the user's own claim of 1M, and Claude Code's documented meaning of
the suffix. Anything else is unknown: never guessed, left to the user.
"""

import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time

from app.ai.model_windows import MIN_WINDOW
from app.ai.provider_presets_sync import current_models

logger = logging.getLogger(__name__)

WINDOW_KEY = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
MAX_CONTEXT_KEY = 'CLAUDE_CODE_MAX_CONTEXT_TOKENS'

#: The window a ``[1m]`` model name declares.
ONE_M_WINDOW = 1_000_000

#: The tier env vars, in the order Claude Code resolves an alias.
TIER_KEYS = {
    'fable': 'ANTHROPIC_DEFAULT_FABLE_MODEL',
    'opus': 'ANTHROPIC_DEFAULT_OPUS_MODEL',
    'sonnet': 'ANTHROPIC_DEFAULT_SONNET_MODEL',
    'haiku': 'ANTHROPIC_DEFAULT_HAIKU_MODEL',
}
_MODEL_KEYS = (
    'ANTHROPIC_MODEL',
    *TIER_KEYS.values(),
    'ANTHROPIC_SMALL_FAST_MODEL',
    'CLAUDE_CODE_SUBAGENT_MODEL',
)

#: Claude Code's own aliases, and the tier each resolves through.
_ALIASES = {
    'default': 'sonnet',
    'best': 'opus',
    'opusplan': 'opus',
    'fable': 'fable',
    'opus': 'opus',
    'sonnet': 'sonnet',
    'haiku': 'haiku',
}

#: Window values earlier presets shipped and the catalog has since
#: replaced, per model: a profile still carrying one was never tuned
#: by its user, so the upgrade moves it to the model's current window.
#: MiniMax shipped half its window (524288, 2026-10-29); Kimi Code
#: shipped 1000000 for its 1M ids and 256000 for its 256K ids until
#: the guide's own numbers were restored (1M = 1048576, 256K = 262144).
_SUPERSEDED = {
    'minimax-m3.1-flash[1m]': {'524288'},
    'minimax-m3.1-flash': {'524288'},
    'minimax-m3[1m]': {'524288'},
    'minimax-m3': {'524288'},
    'k3.1-pro[1m]': {'1000000'},
    'k3.1-pro-highspeed': {'1000000'},
    'k3[1m]': {'1000000'},
    'kimi-for-coding': {'1000000'},
    'k3.1-pro': {'256000'},
    'k3-256k': {'256000'},
    'kimi-for-coding-highspeed': {'256000'},
}

#: Ids retired from the model catalog that a saved profile may still
#: name: Kimi Code's k3[1m] and k3-256k left the dropdown when Kimi
#: announced their retirement (the pay-as-you-go ``kimi-k3[1m]`` is a
#: different product and stays). Their window stays known here so an
#: upgrade keeps the profile valid and brings it to the guide's value.
_RETIRED_WINDOWS = {
    'k3[1m]': 1048576,
    'k3-256k': 262144,
}


class ContextWindowError(ValueError):
    """A non-Claude profile without a usable context window."""


def _name(model: str) -> str:
    return model.strip().lower()


def is_claude_model(model: str) -> bool:
    """Whether Claude Code sizes ``model`` itself (a Claude id or alias).

    Provider-prefixed ids (``anthropic/claude-…``,
    ``us.anthropic.claude-…``) count: Claude Code reads the name.
    """
    name = re.sub(r'\[[^\]]*\]$', '', _name(model))
    return 'claude' in name or name in _ALIASES


def main_model(env: dict) -> str:
    """The model a session runs, alias resolved; '' when none is set.

    An alias main model (``sonnet``) runs whatever its tier var names,
    and no ``ANTHROPIC_MODEL`` at all means Claude Code's default, the
    sonnet tier.
    """
    model = (env.get('ANTHROPIC_MODEL') or '').strip()
    alias = _ALIASES.get(_name(model)) if model else 'sonnet'
    if alias:
        return (env.get(TIER_KEYS[alias]) or '').strip() or model
    return model


def needs_window(env: dict) -> bool:
    """Whether ``env`` runs a model Claude Code cannot size itself."""
    model = main_model(env)
    return bool(model) and not is_claude_model(model)


def _parse(raw: object) -> int | None:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value >= MIN_WINDOW else None


def catalog_window(model: str) -> int | None:
    """The catalog's window for ``model`` (any preset), else ``None``."""
    want = _name(model)
    for entries in current_models().values():
        for entry in entries:
            if _name(entry.get('id', '')) == want and entry.get('window'):
                return int(entry['window'])
    return None


def model_window(model: str) -> int | None:
    """The window ``model`` holds: the catalog's, a retired id's, or 1M
    for ``[1m]``."""
    if not model:
        return None
    window = catalog_window(model)
    if window is None:
        window = _RETIRED_WINDOWS.get(_name(model))
    if window is None and _name(model).endswith('[1m]'):
        window = ONE_M_WINDOW
    return window


def window_missing(env: dict) -> bool:
    """A non-Claude profile with no usable auto-compact window."""
    return needs_window(env) and _parse(env.get(WINDOW_KEY)) is None


def check_window(env: dict) -> None:
    """Refuse a non-Claude profile whose window is missing or invalid."""
    if not needs_window(env):
        return
    if _parse(env.get(WINDOW_KEY)) is None:
        raise ContextWindowError(
            f'{WINDOW_KEY} is required for {main_model(env)}: set it to'
            f" the model's context window in tokens (at least"
            f' {MIN_WINDOW}), or the task fails once the conversation'
            ' outgrows the model.'
        )


def fill_max_context(env: dict) -> bool:
    """Set ``MAX_CONTEXT_KEY`` to the window when every model holds it.

    Never overwrites a value, and never sets one a named model is not
    known to hold — the variable sizes every tier at once.
    """
    window = _parse(env.get(WINDOW_KEY))
    if window is None or env.get(MAX_CONTEXT_KEY):
        return False
    models = {env[k].strip() for k in _MODEL_KEYS if (env.get(k) or '').strip()}
    models = {m for m in models if _name(m) not in _ALIASES}
    if not models:
        return False
    for model in models:
        known = model_window(model)
        if known is None or known < window:
            return False
    env[MAX_CONTEXT_KEY] = str(window)
    return True


def prepare_env(env: dict) -> dict:
    """The save-time contract: refuse a missing window, fill the rest."""
    check_window(env)
    fill_max_context(env)
    return env


def upgrade_env(env: dict) -> bool:
    """Bring one stored profile env up to the contract; True if changed.

    A missing window gets the model's (the catalog's, or 1M for a
    ``[1m]`` name); a window an earlier preset shipped and the catalog
    has since replaced moves to the current one, and max-context follows
    it where every model holds it. A profile whose window the user set
    is never touched — not even beside it — and an unknown model is
    left as it is.
    """
    if not needs_window(env):
        return False
    model = main_model(env)
    current = (env.get(WINDOW_KEY) or '').strip()
    superseded = _SUPERSEDED.get(_name(model), set())
    window = model_window(model)
    if window is None or (current and current not in superseded):
        return False
    env[WINDOW_KEY] = str(window)
    if (env.get(MAX_CONTEXT_KEY) or '').strip() in superseded:
        env[MAX_CONTEXT_KEY] = str(window)
    fill_max_context(env)
    return True


def upgrade_profiles_file(path: Path) -> list[str]:
    """Upgrade every profile in ``path``; the ids changed.

    Idempotent (a second run changes nothing). Before the first write
    the original is kept beside it, and the write is atomic, so an
    interrupted upgrade leaves either the old file or the new one.
    """
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    changed = [
        pid
        for pid, profile in (data.get('profiles') or {}).items()
        if isinstance(profile, dict)
        and isinstance(profile.get('env'), dict)
        and upgrade_env(profile['env'])
    ]
    if not changed:
        return []
    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup = path.with_name(f'{path.name}.bak-context-window-{stamp}')
    backup.write_bytes(path.read_bytes())
    write_json_atomic(path, data)
    logger.info(
        'context window filled for profiles %s (backup %s)',
        ', '.join(changed),
        backup.name,
    )
    return changed


def write_json_atomic(path: Path, data: dict) -> None:
    """Write ``data`` to ``path`` via a sibling temp file + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, indent=2)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
