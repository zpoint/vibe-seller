"""Validation of the provider-preset catalog (synced or bundled).

Extracted from :mod:`app.ai.provider_presets_sync` (which keeps the
fetch / cache / serve layers) to keep that module under the 800-line
limit. Everything here is pure: dict in, dict or ``None`` out.

The fetched body configures API endpoints, so it is treated as
hostile: unknown fields are dropped, env keys are allowlisted,
``ANTHROPIC_BASE_URL`` must be ``https`` (and both it and
``ANTHROPIC_MODEL`` are required), and ``load_global_mcp`` can never
turn on. A preset that fails validation is dropped — falling back to
the bundled copy of the same id where one exists — and a body that
parses but yields no valid preset is rejected wholesale (see
:func:`resolve_catalog` for the bundled floor).
"""

import re
from urllib.parse import urlsplit

from app.ai.model_sources import MODEL_SOURCES
from app.ai.model_windows import valid_window, with_bundled_windows
from app.ai.provider_presets import PROVIDER_MODELS, PROVIDER_PRESETS

# Per-field length caps. Everything here ends up on a config page or
# in an env var; nothing legitimate is anywhere near these.
_MAX_ID = 40
_MAX_LABEL = 200
_MAX_DESC = 500
_MAX_ENV_VALUE = 2000
_MAX_PRESETS = 100
_MAX_MODELS = 50

_PRESET_ID_RE = re.compile(r'^[a-z0-9_]{1,40}$')
_LEAD_LANG_RE = re.compile(r'^[a-z]{2,3}$')  # base UI-language code
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f]')

# Env keys a preset may set. Everything else is a rejection — in
# particular every key that could carry a credential
# (ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY), redirect traffic
# (HTTPS_PROXY / NODE_OPTIONS) or switch provider backends
# (CLAUDE_CODE_USE_BEDROCK / VERTEX).
_ENV_KEYS = frozenset({
    'ANTHROPIC_BASE_URL',
    'ANTHROPIC_MODEL',
    'CLAUDE_CODE_SUBAGENT_MODEL',
    'API_TIMEOUT_MS',
    'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC',
    'ENABLE_TOOL_SEARCH',
    'CLAUDE_CODE_EFFORT_LEVEL',
    'CLAUDE_CODE_AUTO_COMPACT_WINDOW',
    'CLAUDE_CODE_MAX_CONTEXT_TOKENS',
})
_TIER_MODEL_RE = re.compile(r'^ANTHROPIC_DEFAULT_[A-Z]+_MODEL$')


class PresetsSourceError(ValueError):
    """The fetched body is not a parseable provider-presets module."""


def _env_key_allowed(key: str) -> bool:
    """Whether ``key`` is an env var a preset may set."""
    return key in _ENV_KEYS or bool(_TIER_MODEL_RE.match(key))


def _text_ok(value: object, max_len: int) -> bool:
    """Whether ``value`` is a non-empty, single-field-length string.

    Control characters are rejected everywhere: these strings land in
    env vars, log lines and a UI, and no legitimate name, label or
    endpoint value carries one.
    """
    return (
        isinstance(value, str)
        and 0 < len(value) <= max_len
        and not _CONTROL_RE.search(value)
    )


def _valid_base_url(url: str) -> bool:
    """Whether ``url`` is a plausible Anthropic-compatible endpoint.

    ``https`` only, a host, no credentials-in-URL, no whitespace.
    A ``{Placeholder}`` host (``qwen_intl``'s ``{WorkspaceId}``) is
    deliberately legal — the UI blocks saving until the user replaces
    it, so the catalog must be able to carry it.
    """
    if not _text_ok(url, _MAX_ENV_VALUE):
        return False
    if any(ch.isspace() for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme == 'https'
        and bool(parts.netloc)
        and '@' not in parts.netloc
    )


def _validate_env(env: object) -> dict | None:
    """Validate a preset ``env`` mapping; ``None`` when invalid.

    Every key must be allowlisted and every value a plain string:
    one disallowed key (an auth token, a proxy, a backend switch)
    invalidates the whole preset. ``ANTHROPIC_BASE_URL`` and
    ``ANTHROPIC_MODEL`` are REQUIRED — the model id is what the
    preset's dropdown is checked against, so a preset without one can
    only be half a config.
    """
    if not isinstance(env, dict) or not env:
        return None
    out: dict[str, str] = {}
    for key, value in env.items():
        if not _env_key_allowed(key):
            return None
        if not _text_ok(value, _MAX_ENV_VALUE):
            return None
        out[key] = value
    if not _valid_base_url(out.get('ANTHROPIC_BASE_URL', '')):
        return None
    if not _text_ok(out.get('ANTHROPIC_MODEL'), _MAX_ENV_VALUE):
        return None
    return out


def _validate_models(entries: object, default_id: str) -> list | None:
    """Validate one preset's model dropdown; ``None`` when invalid.

    Unknown fields are dropped. The preset's own ``ANTHROPIC_MODEL``
    must be one of the options (anywhere: the list is ordered newest
    first, and the UI highlights the default) — so a model list that
    disagrees with its preset is rejected with the preset rather than
    served incoherently.
    """
    if not isinstance(entries, list) or not entries:
        return None
    if len(entries) > _MAX_MODELS:
        return None
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        model_id = entry.get('id')
        label = entry.get('label')
        if not _text_ok(model_id, _MAX_LABEL):
            return None
        if not _text_ok(label, _MAX_LABEL):
            return None
        item = {'id': model_id, 'label': label}
        if 'window' in entry:
            if not valid_window(entry['window']):
                return None
            item['window'] = entry['window']
        context = entry.get('context')
        if context is not None:
            if not _text_ok(context, _MAX_LABEL):
                return None
            item['context'] = context
        if 'vision' in entry:
            if not isinstance(entry['vision'], bool):
                return None
            item['vision'] = entry['vision']
        if 'i18n' in entry:
            i18n = _validate_i18n(entry['i18n'], ('label',))
            if i18n is None:
                return None
            if i18n:
                item['i18n'] = i18n
        out.append(item)
    if default_id not in {item['id'] for item in out}:
        return None
    return out


#: Guide-link languages; and the UI languages a catalog entry may
#: carry translations for (English is the entry's own text).
_GUIDE_LANGS = ('zh', 'en')
_I18N_LANGS = ('zh',)


def _validate_i18n(value: object, fields: tuple[str, ...]) -> dict | None:
    """Validate an entry's ``i18n`` block: ``{lang: {field: text}}``.

    Only known languages and the entry's own display fields are kept;
    anything else is dropped. Returns ``None`` when a kept value is not
    sane text, so the caller rejects the entry.
    """
    if not isinstance(value, dict):
        return None
    out: dict = {}
    for lang in _I18N_LANGS:
        texts = value.get(lang)
        if texts is None:
            continue
        if not isinstance(texts, dict):
            return None
        kept = {}
        for field in fields:
            if field in texts:
                if not _text_ok(texts[field], _MAX_LABEL):
                    return None
                kept[field] = texts[field]
        if kept:
            out[lang] = kept
    return out


def _valid_link(url: object) -> bool:
    """Whether ``url`` may be shown to the user as a clickable link.

    ``https`` only, a host, no credentials-in-URL, no whitespace and no
    ``{Placeholder}``: unlike a base URL, a link is followed as-is.
    """
    if not _text_ok(url, _MAX_ENV_VALUE) or '{' in url:
        return False
    return _valid_base_url(url)


def _validate_links(preset: dict, out: dict) -> bool:
    """Copy the optional ``purchase_url`` / ``guide_url`` into ``out``.

    ``guide_url`` maps a UI language to our docs section; unknown
    languages are dropped. Returns False when a present link is
    malformed, so the caller drops the preset.
    """
    buy = preset.get('purchase_url')
    if buy is not None:
        if not _valid_link(buy):
            return False
        out['purchase_url'] = buy
    guide = preset.get('guide_url')
    if guide is not None:
        if not isinstance(guide, dict):
            return False
        kept = {}
        for lang in _GUIDE_LANGS:
            if lang in guide:
                if not _valid_link(guide[lang]):
                    return False
                kept[lang] = guide[lang]
        if kept:
            out['guide_url'] = kept
    return True


def _validate_preset(preset_id: object, preset: object) -> dict | None:
    """Validate one preset; ``None`` when it must not be served.

    Unknown fields are DROPPED (never passed through to the UI) and
    ``load_global_mcp`` is normalized to ``False`` — remote content
    must never turn on loading the user's global MCP servers.
    """
    if not isinstance(preset_id, str) or not _PRESET_ID_RE.match(preset_id):
        return None
    if not isinstance(preset, dict):
        return None
    if not _text_ok(preset.get('name'), _MAX_LABEL):
        return None
    if preset.get('load_global_mcp', False) is not False:
        return None
    env = _validate_env(preset.get('env'))
    if env is None:
        return None

    out: dict = {'name': preset['name'], 'load_global_mcp': False, 'env': env}
    for field, cap in (
        ('description', _MAX_DESC),
        ('group', _MAX_LABEL),
        ('variant', _MAX_LABEL),
    ):
        value = preset.get(field)
        if value is None:
            continue
        if not _text_ok(value, cap):
            return None
        out[field] = value
    # A ``model_source`` this release cannot serve (one a newer
    # ``main`` knows) is dropped like any unknown field — the preset
    # works, minus the live picker.
    source = preset.get('model_source')
    if isinstance(source, str) and source in MODEL_SOURCES:
        out['model_source'] = source
    # ``lead_languages``: base UI-language codes whose preset button
    # leads the row for them (a bad value, or an older release that
    # doesn't know the field, drops it — never the preset).
    lead = preset.get('lead_languages')
    if isinstance(lead, list | tuple) and 0 < len(lead) <= 8:
        if all(isinstance(c, str) and _LEAD_LANG_RE.match(c) for c in lead):
            out['lead_languages'] = list(lead)
    # ``default_models_by_language``: the default model the profile
    # modal resolves per base UI-language code, falling back to the
    # preset's ANTHROPIC_MODEL — same drop-not-fatal contract.
    defaults = preset.get('default_models_by_language')
    if (
        isinstance(defaults, dict)
        and 0 < len(defaults) <= 16
        and all(
            isinstance(code, str)
            and _LEAD_LANG_RE.match(code)
            and _text_ok(model, _MAX_LABEL)
            for code, model in defaults.items()
        )
    ):
        out['default_models_by_language'] = {
            code: model.strip() for code, model in defaults.items()
        }
    if not _validate_links(preset, out):
        return None
    if 'i18n' in preset:
        i18n = _validate_i18n(preset['i18n'], ('name', 'group', 'variant'))
        if i18n is None:
            return None
        if i18n:
            out['i18n'] = i18n
    return out


def validate(presets: object, models: object) -> tuple[dict, dict] | None:
    """Validate a whole parsed catalog; ``None`` = reject the body.

    Per-preset failure drops just that preset (the caller may fall
    back to the bundled copy of the same id). Model lists for unknown
    preset ids are ignored. A catalog with no surviving preset, or
    with more entries than :data:`_MAX_PRESETS`, is rejected whole —
    the caller keeps whatever it was already serving.
    """
    if not isinstance(presets, dict) or not isinstance(models, dict):
        return None
    if len(presets) > _MAX_PRESETS:
        return None

    out_presets: dict[str, dict] = {}
    out_models: dict[str, list] = {}
    for preset_id, preset in presets.items():
        validated = _validate_preset(preset_id, preset)
        if validated is None:
            continue
        entries = models.get(preset_id)
        if entries is not None:
            # A preset and its dropdown are one contract (the list
            # offers the preset's ANTHROPIC_MODEL); a mismatched pair
            # falls back to the bundled copy together.
            dropdown = _validate_models(
                entries, validated['env']['ANTHROPIC_MODEL']
            )
            if dropdown is None:
                continue
            out_models[preset_id] = dropdown
        out_presets[preset_id] = validated

    if not out_presets:
        return None
    return out_presets, out_models


def resolve_catalog(presets: object, models: object) -> tuple[dict, dict]:
    """Validate a fetched catalog over the bundled one as a floor.

    Two rules, in order:

    * A fetched preset that FAILS validation is dropped — and, when
      the bundled catalog has that id, the BUNDLED version is used
      instead, so a hostile edit can only ever fall back to what the
      release shipped.
    * A bundled id the body omits is served from bundled too. The
      bundled catalog is the floor: whatever a release shipped can
      never disappear because ``main`` was stale, partial or pruned
      at fetch time. Ids that exist ONLY upstream (a preset a synced
      install picked up earlier) do live and die with ``main``, so
      upstream removals still reach new profiles.

    Raises :class:`PresetsSourceError` when the body must be rejected
    wholesale (nothing valid survives) — the caller keeps whatever it
    was already serving rather than resetting to the floor.
    """
    result = validate(presets, models)
    if result is None:
        raise PresetsSourceError('no valid preset in source')
    out_presets, out_models = result
    for preset_id, entries in out_models.items():
        out_models[preset_id] = with_bundled_windows(preset_id, entries)
    for preset_id in PROVIDER_PRESETS:
        if preset_id in out_presets:
            continue
        # Missing or rejected upstream, known to this release.
        out_presets[preset_id] = dict(PROVIDER_PRESETS[preset_id])
        out_models[preset_id] = list(PROVIDER_MODELS.get(preset_id, []))
    return out_presets, out_models
