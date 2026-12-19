"""The ONE place an MCP tool result gets its secrets masked — and the
ONE place a masked secret sent back in is restored.

Design rule (the ops-expansion brief): API keys, passwords, OAuth
tokens, SMTP/IMAP passwords, bot webhook secrets and the kie.ai key
are **write-only** over MCP. Every read/list/get/create/update
result from the operator-parity tools passes through
:func:`redact` before it is returned, so a secret cannot leak by a
tool forgetting to trim one field — the mask is not per-tool
knowledge, it is a property of the layer.

The write side of the SAME contract is :func:`restore_masked`: an
agent that reads a resource, edits one field and posts the whole
thing back sends our masks back too, and routes persist what they
are given — without the restore, the echoed mask would overwrite
the real secret in storage. Every create/update action that accepts
a secret-classified argument goes through it (enforced by a drift
guard on the served schemas, like the read side).

How a field NAME is judged, in precedence order:

1. it is in ``SECRET_EXACT_KEYS`` — secrets whose name alone looks
   innocent (``webhook_url``: a WeCom/DingTalk webhook URL
   *carries* its key in the query string or path);
2. it is in ``PLAINTEXT_FIELDS`` — explicitly classified as not a
   secret, which also lets a pattern-LOOKING name through on
   purpose (``has_secret`` is a bool; ``kie_api_key_masked`` and
   ``webhook_url_masked`` are the route's own masks — re-masking a
   mask only destroys information the web UI shows);
3. otherwise its name matches ``_SECRET_KEY_RE`` (password /
   secret / api_key / token / credential / private_key,
   case-insensitive) — masked automatically, so the common drift
   (a new ``smtp_password`` on a schema) is covered with no code
   change.

Inside an ``env`` dict (a profile's environment variables) there is
a FOURTH, wider rule (:func:`is_secret_env_key`): any key containing
``key`` is a secret. ``env`` values are arbitrary strings the
profile's owner typed, and provider credential names that miss the
general pattern (``MY_PROVIDER_KEY``) are the norm there; the rule
is scoped to env dicts so plain fields like ``keyword`` stay
plaintext.

Every field of the wrapped resources' response models sits in
``SECRET_EXACT_KEYS`` or ``PLAINTEXT_FIELDS`` or matches the
pattern — and a drift test
(``tests/unit/test_agent_mcp_redact.py``) enforces it: a NEW field
on one of those models that matches nothing fails the test until
somebody classifies it (secret → pattern/exact set, or plaintext →
allowlist). Without the allowlist, "new field" would be
indistinguishable from "new leak".

A value that is ``None`` or empty stays as it is — "not set" is
not a leak, and turning it into ``'****'`` would lie that a secret
exists. A non-string under a secret name (a bool, a number) also
passes: there is nothing to read from it.

The write path is untouched: an action that ACCEPTS a secret
(create/update) takes the plaintext argument and hands it to the
route; only results going back out are masked.
"""

from pathlib import Path
import re
from typing import NamedTuple

from pydantic import BaseModel

from app.agent_mcp.support import GUIDE_TROUBLESHOOTING, ToolError
from app.config import VIBE_SELLER_DIR

# Substring pattern on the lowercased field name. Substring, not
# word-boundary: ``encrypted_password`` and ``client_secret_enc``
# must both match, and no unclassified plaintext field in scope
# contains these substrings (the drift test pins that).
_SECRET_KEY_RE = re.compile(
    r'password|passwd|secret|api[_-]?key|apikey|token|credential|'
    r'private[_-]?key'
)

# Secrets whose NAME does not match the pattern. Checked FIRST —
# an exact-secret is a secret even if someone also allowlists it.
SECRET_EXACT_KEYS = frozenset({
    # A chat-bot webhook URL embeds its key (?key=…, ?access_token=…)
    # or a path token. The REST single-bot GET returns it raw for the
    # edit form; over MCP it is masked (rule: write-only).
    'webhook_url',
})

# Fields explicitly classified as not-a-secret. Second in
# precedence: an explicit classification overrides the pattern —
# see the masked-mask and boolean-flag entries below.
PLAINTEXT_FIELDS = frozenset({
    # StoreResponse / store results. ``browser_oauth`` is the Ziniao
    # browser PROFILE selector, shown in the UI's store form; it
    # grants nothing without the local Ziniao client.
    'id',
    'name',
    'slug',  # the store's folder name under stores/
    'browser_backend',
    'browser_config',
    'ziniao_account_id',
    'browser_oauth',
    'platforms',
    'countries',
    'platform_countries',
    # Whether any marketplace holds an Amazon Ads authorization — a
    # boolean flag, not a credential.
    'ads_authorized',
    'created_at',
    'updated_at',
    # ZiniaoBrowserProfile
    'browser_name',
    # ZiniaoAccountResponse (the model has no password field at all)
    'company',
    'username',
    'socket_port',
    'client_path',
    # EmailAccountResponse (the model has no password field at all)
    'email',
    'imap_host',
    'imap_port',
    'use_ssl',
    'smtp_host',
    'smtp_port',
    'smtp_use_tls',
    'allow_send',
    # StoreEmailLinkResponse
    'store_id',
    'email_account_id',
    # sync_now's result: when the mailbox was last pulled.
    'last_polled_at',
    # ChatBotResponse / ChatBotSummary. ``security_mode`` names WHICH
    # of the platform's security settings a bot uses ('sign',
    # 'keyword', 'ip') — a config choice the form renders, not a
    # credential; the value it refers to is the separately classified
    # ``secret``.
    'platform',
    'keyword',
    'security_mode',
    'can_send_file',
    # The route's own masks — public by design.
    'webhook_url_masked',
    'kie_api_key_masked',
    # Boolean flags whose names merely LOOK secret-like.
    'has_secret',
    'kie_api_key_set',
    # Profile env keys that merely LOOK secret-like: a CONTEXT WINDOW
    # SIZE (a plain number, edited in the profile form's Advanced
    # section), not a credential. Without this entry the name pattern
    # would mask it out of the presets and the profile lists.
    'CLAUDE_CODE_MAX_CONTEXT_TOKENS',
    # TaskResponse usage meter (app/task_usage.py): integer token
    # COUNTS from the model API, not credentials.
    'input_tokens',
    'output_tokens',
    'cache_read_tokens',
    'cache_write_tokens',
    'context_tokens',
})


def is_secret_key(name: str) -> bool:
    """Whether a field NAME is classified as carrying a secret."""
    if name in SECRET_EXACT_KEYS:
        return True
    if name in PLAINTEXT_FIELDS:
        return False
    return bool(_SECRET_KEY_RE.search(name.lower()))


def is_secret_env_key(name: str) -> bool:
    """Whether an ENV-VAR name (a key inside a profile ``env``) is one.

    ``env`` values are arbitrary strings the profile's owner typed —
    provider credential names that miss the general pattern are the
    norm there (``MY_PROVIDER_KEY``), so inside an env dict any name
    containing ``key`` counts as a secret, on top of the general
    classifier. Scoped to env dicts ONLY: a response field merely
    containing "key" (``keyword`` on a chat bot) is not a secret, and
    the env names that are not credentials (``ANTHROPIC_BASE_URL``,
    ``*_MODEL``) contain no "key" and keep passing.
    """
    return is_secret_key(name) or 'key' in name.lower()


# The dict-valued argument/result whose KEYS are env-var names and so
# are classified with :func:`is_secret_env_key` instead.
_ENV_KEY = 'env'


# ── host-path rewriting — the OTHER outbound guarantee ─────────
#
# A transcript, task result, notice or error text that quotes an
# absolute server path teaches an external agent where this machine
# keeps its files (M5: agents read their task's workspace straight
# off disk once ``get_task_log`` showed them
# ``~/.vibe-seller-…/tasks/<id>/``). One pass, at the same dispatcher
# chokepoint as the secret mask, rewrites those prefixes to
# workspace-relative / ``~``-relative forms.
#
# NOT rewritten: the top-level ``content``/``blob`` of a FILE READ —
# the bytes the caller asked for are data, not metadata, and silently
# editing them would change what the user asked to read (pinned by a
# byte-identical unit test). Nested ``content`` keys (transcript
# messages, chat messages) are metadata and ARE rewritten.

#: Top-level result keys that carry a file's raw text/bytes.
RAW_FILE_KEYS = ('content', 'blob')

#: Field names whose values are machine-readable PATHS the tool's
#: contract tells the caller to use (``db_path`` in
#: ``manage_email_account``'s ``info_by_store``: the mail-DB location
#: the query notes reference, and the value tests verify against the
#: real location). The rewriter targets PROSE — paths quoted
#: incidentally in transcripts, results and error texts — not a path
#: a tool deliberately serves as data; rewriting that would corrupt
#: the tool's own output. Classified by name, like the secret sets.
PATH_VALUE_KEYS = frozenset({'db_path'})


def _is_windows_shaped(path: str) -> bool:
    """A drive-letter or backslash path — judged from the string, not
    the host OS, so tests can inject Windows-shaped pairs anywhere."""
    return '\\' in path or bool(re.match(r'[A-Za-z]:[\\/]', path))


def _segments(path: str) -> list[str]:
    return [part for part in re.split(r'[\\/]+', path) if part]


def _workspace_label(workspace: str, home: str) -> str:
    """The bare-workspace replacement: THIS install's home, as a
    ``~``-relative label.

    Never a hardcoded ``'~/.vibe-seller'``: that named whatever
    directory happened to sit at the default location — on a machine
    with several installs it pointed an agent at the wrong, REAL one.
    Separator-agnostic string math (not ``Path.relative_to``, which
    judges separators by the HOST OS and so cannot compare a
    Windows-shaped pair on macOS — tests inject exactly those).
    """
    ws = _segments(workspace)
    hm = _segments(home)
    if _is_windows_shaped(workspace):
        # A Windows path is case-insensitive: ``c:\users\u`` is home.
        under_home = [s.lower() for s in ws[: len(hm)]] == [
            s.lower() for s in hm
        ]
    else:
        under_home = ws[: len(hm)] == hm
    if under_home and len(ws) > len(hm):
        return '~/' + '/'.join(ws[len(hm) :])
    # Not under the user's home (a CI temp dir, a dedicated volume):
    # a label from the directory's own name. It matches no real
    # directory under ``~`` — test homes carry unique suffixes — it
    # only says "the server's workspace home".
    return '~/' + (ws[-1] if ws else '')


# One separator in Windows-shaped text: a forward slash, or a RUN of
# backslashes — one in prose (``C:\Users\u``), two inside a
# JSON-escaped tool-call record (``C:\\Users\\u``), four when that
# record is escaped again.
_WINDOWS_SEP = r'(?:\\+|/)'

# A bare prefix matches only where a path could actually end: not
# followed by a name character. Word chars, dots and hyphens continue
# a path segment (``xavier``, ``-e2e``); everything else — end of
# string, a separator, whitespace, quotes, punctuation — is a
# boundary. Applies to every spelling: the M6 boundary rule.
_BARE_BOUNDARY = re.compile(r'(?![\w.\-])')

# What continues a path after a matched prefix: any run without
# whitespace or quotes. (A path with SPACES ends the run early and its
# tail keeps its original separators — cosmetic only; the host
# prefix, the leak, is already gone.)
_TAIL_RUN = re.compile(r'[^\s"\'`]*')


class _Base(NamedTuple):
    """One directory to rewrite, in every spelling it can take."""

    pattern: re.Pattern
    #: Cheap pre-check — the last segment, lowercased when Windows.
    needle: str
    windows: bool
    #: What replaces ``<base><sep>`` (the tail follows it).
    terminated_repl: str
    #: What replaces a bare ``<base>`` at a path boundary.
    bare_repl: str


def _base(path: str, terminated_repl: str, bare_repl: str) -> _Base | None:
    """The matcher for *path* in every spelling it can take in text.

    A POSIX path has one spelling. A Windows path has many, and one
    transcript carries several: separators may be ``\\``, a JSON-escaped
    ``\\\\`` or ``/``, in any mix (``str(Path)`` joined with a ``/``
    tail); the drive may read ``C:``, ``c:`` or a POSIX view of it —
    ``/c`` (Git Bash, which the Bash tool runs on Windows), ``/mnt/c``
    (WSL), ``/cygdrive/c``; and the file system ignores case. So the
    matcher is built from the path's SEGMENTS, not from a list of
    literal spellings that a new shape slips past.
    """
    segments = _segments(path)
    windows = _is_windows_shaped(path)
    if windows:
        head = ''
        drive = re.fullmatch(r'([A-Za-z]):', segments[0]) if segments else None
        if drive:
            letter = drive.group(1)
            # The POSIX views must start a path — ``/c`` inside
            # ``/abc/c/Users`` is not the C: drive.
            head = rf'(?:{letter}:|(?<![\w.\-])(?:/mnt|/cygdrive)?/{letter})'
            segments = segments[1:]
        sep, flags = _WINDOWS_SEP, re.IGNORECASE
    else:
        head, sep, flags = '', '/', 0
    if not segments:
        return None  # a bare root names no directory worth hiding
    body = head + ''.join(sep + re.escape(part) for part in segments)
    needle = segments[-1].lower() if windows else segments[-1]
    return _Base(
        re.compile(body, flags), needle, windows, terminated_repl, bare_repl
    )


def _separator_width(prefix: str) -> int:
    """The backslash run this spelling separates with (0 = ``/``)."""
    return max((len(run) for run in re.findall(r'\\+', prefix)), default=0)


def _terminator(text: str, end: int, width: int) -> int:
    """Length of the separator that continues the path at *end*.

    A ``/`` always continues it (``str(Path)`` + ``'/tasks/x'``). A
    backslash run continues it only at the prefix's own width: inside
    a JSON-escaped record (width 2) a SINGLE backslash is an escape
    (``\\n``, ``\\"``), not a separator.
    """
    if text.startswith('/', end):
        return 1
    if width and re.match(rf'\\{{{width}}}(?!\\)', text[end : end + width + 1]):
        return width
    return 0


def _normalise_tail(tail: str, width: int) -> str:
    """One separator convention (``/``) inside a rewritten tail: the
    backslash runs of the prefix's own width; an escape stays."""
    if not width:
        return tail
    return re.sub(rf'(?<!\\)\\{{{width}}}(?!\\)', '/', tail)


# Compiled bases, keyed by the (workspace, home) pair they were built
# for. The pair is read per call (a cached TABLE would freeze whatever
# install imported the module first); only the compilation is
# memoised.
_RULE_CACHE: dict[tuple[str, str], tuple[_Base, ...]] = {}


def _rewrite_rules(workspace: str, home: str) -> tuple[_Base, ...]:
    """The bases for one (workspace, home) pair — the workspace FIRST:
    its path starts with the home path, so a home rewrite run first
    would eat the workspace prefix and leave a hybrid of both labels."""
    key = (workspace, home)
    cached = _RULE_CACHE.get(key)
    if cached is None:
        bases = (
            _base(workspace, '', _workspace_label(workspace, home)),
            _base(home, '~/', '~'),
        )
        cached = tuple(base for base in bases if base is not None)
        _RULE_CACHE[key] = cached
    return cached


def _rewrite_base(text: str, base: _Base) -> str:
    """*text* with every spelling of one base rewritten."""
    if base.needle not in (text.lower() if base.windows else text):
        return text
    out = []
    position = 0
    for match in base.pattern.finditer(text):
        if match.start() < position:
            continue  # inside a tail already consumed
        end = match.end()
        width = _separator_width(match.group(0))
        out.append(text[position : match.start()])
        step = _terminator(text, end, width)
        if step:
            tail = _TAIL_RUN.match(text, end + step).group(0)
            out.append(base.terminated_repl + _normalise_tail(tail, width))
            position = end + step + len(tail)
        elif _BARE_BOUNDARY.match(text, end):
            out.append(base.bare_repl)
            position = end
        else:
            # A longer name sharing the prefix — another directory.
            out.append(match.group(0))
            position = end
    out.append(text[position:])
    return ''.join(out)


def _rewritten_text(text: str, rules: tuple[_Base, ...]) -> str:
    for base in rules:
        text = _rewrite_base(text, base)
    return text


def _default_rules() -> tuple:
    """The rules for THIS process's workspace and home (per call:
    tests set VIBE_HOME per process and a module-level table would
    freeze whatever install imported the module first; only the regex
    compilation is cached, by pair)."""
    return _rewrite_rules(str(VIBE_SELLER_DIR), str(Path.home()))


def _rewrite_with(value, rules: tuple, *, _depth: int = 0):
    """The rewrite walk for one rule set (see rewrite_host_paths)."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _depth == 0 and key in RAW_FILE_KEYS:
                out[key] = item
            elif isinstance(key, str) and key in PATH_VALUE_KEYS:
                # A machine-readable path the tool serves as data —
                # see PATH_VALUE_KEYS.
                out[key] = item
            else:
                out[key] = _rewrite_with(item, rules, _depth=_depth + 1)
        return out
    if isinstance(value, list | tuple):
        return [_rewrite_with(item, rules, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return _rewritten_text(value, rules)
    return value


def host_path_rewriter(workspace: str, home: str):
    """A :func:`rewrite_host_paths` for ONE (workspace, home) pair.

    The served path rewrites with the process's own directories; this
    builder exists so tests can inject Windows-shaped pairs
    (``C:\\Users\\u\\.vibe-seller`` and friends) and pin the
    separator/escape variants on any host OS.
    """
    rules = _rewrite_rules(workspace, home)
    return lambda value: _rewrite_with(value, rules)


def rewrite_host_paths(value, *, _depth: int = 0):
    """A copy of *value* with absolute host paths made relative.

    Walks dicts, lists and strings recursively; the input is never
    mutated. The workspace root (``<VIBE_HOME>/``) is stripped to a
    workspace-relative path, the user's home to ``~/`` — so
    ``/Users/who/.vibe-seller/tasks/<id>/x.md`` reads back as
    ``tasks/<id>/x.md`` and nothing an external agent could turn
    into local disk access survives. Every spelling of those
    prefixes is matched (see :func:`_base`: any separator mix, the
    drive's POSIX views, any case on Windows), rewritten tails are
    normalised to ``/``, and the bare forms keep the boundary rule
    (a longer name sharing the prefix is a different directory, left
    alone). At the TOP level of a result, :data:`RAW_FILE_KEYS` are
    passed through untouched (see above); anywhere in the tree,
    :data:`PATH_VALUE_KEYS` are (a path a tool serves as data).
    """
    return _rewrite_with(value, _default_rules())


def mask_secret(value):
    """Mask one secret value, keeping the last 4 characters.

    A caller that just WROTE the secret still gets the mask: the
    write path takes the plaintext, the read path never gives it
    back.

    A URL is masked WHOLE, no last-4: for a webhook URL the secret
    IS the tail (``?key=…``, a path token), so "keep the last 4"
    would keep exactly the part that must not leave the server
    (pinned by a unit test).
    """
    if not isinstance(value, str) or not value:
        return value
    if value.startswith(('http://', 'https://')):
        return '****'
    if len(value) <= 4:
        return '****'
    return f'****{value[-4:]}'


def redact(value, *, env_scope: bool = False):
    """A copy of *value* with every secret-named field masked.

    Walks dicts, lists and pydantic models recursively. The input is
    never mutated. Anything else (str, int, bool, None, datetime) is
    returned as-is. Keys inside an ``env`` dict are judged with
    :func:`is_secret_env_key` (env-var names have their own, wider
    secret shapes).

    The enforcement point for MCP tool results is the DISPATCHER
    (``router._call_tool`` masks every result before it is
    serialised); the per-tool ``redact()`` calls are a second line,
    not the guarantee.
    """
    if isinstance(value, BaseModel):
        return redact(value.model_dump())
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            classify = is_secret_env_key if env_scope else is_secret_key
            if isinstance(key, str) and classify(key):
                out[key] = (
                    mask_secret(item)
                    if item is None or isinstance(item, str)
                    else redact(item)
                )
            else:
                out[key] = redact(item, env_scope=key == _ENV_KEY)
        return out
    if isinstance(value, list | tuple):
        return [redact(item, env_scope=env_scope) for item in value]
    return value


# ── the write side of the same contract ───────────────────────
#
# redact() makes every secret an agent can READ a mask — so the
# natural get → edit → update flow sends those masks BACK. Routes
# persist what they are given (ProfileManager.update_profile does a
# top-level dict.update; a create/update body is stored verbatim),
# so an echoed mask would OVERWRITE the real secret with "****1234".
# The fix is not per-resource honesty checks; it is the mirror of
# the read side: every value we might have handed out as a mask is
# recognised on the way in and restored to the stored secret.


# Argument names that are not secrets themselves but whose VALUES
# are dicts that carry secret-classified keys (a profile's ``env``).
# The write-side drift guard treats them like secret arguments.
SECRET_ARGUMENT_HINTS = frozenset({'env'})


def is_mask(value) -> bool:
    """Whether *value* is exactly a shape a server-side masker emits.

    Two maskers, same shapes with different fills:

    * :func:`mask_secret` — ``'****'`` / ``'****'`` + 4 chars;
    * ``app.vision.mask_key`` (the route's own display mask, e.g. the
      kie.ai key in Settings → AI → Vision) — ``'••••'`` / ``'••••'``
      + 4 chars. Recognising it is what makes an echoed
      ``kie_api_key_masked`` restorable instead of a "fresh secret"
      that silently stores the bullets.

    Matching the exact shapes — not "starts with ****" — keeps a
    longer real secret that happens to contain asterisks out of the
    net.
    """
    if not isinstance(value, str):
        return False
    return any(
        value == prefix or (len(value) == 8 and value.startswith(prefix))
        for prefix in ('****', '••••')
    )


def restore_masked(
    incoming, stored, *, env_scope: bool = False, empty_stays: bool = False
):
    """The write-side counterpart of :func:`redact`.

    Walks *incoming* (the payload an agent sent) against *stored*
    (the same-shape value the server currently holds, fetched by the
    tool through the resource's own read path). For every
    secret-classified field:

    * a value that is one of OUR masks is replaced with the stored
      secret — the agent echoed what it read, and meant "keep it";
    * a mask with NO stored value raises :class:`ToolError`: the
      agent believes it sent a secret, and silently storing (or
      dropping) the mask would let it believe a credential was set
      when none exists. The error says what to do: send the real
      secret or omit the field;
    * anything else passes through untouched — a fresh real secret
      is a legitimate write.

    *empty_stays* (the REST contract for edit forms, not the MCP
    one) additionally treats an EMPTY STRING like a mask: a password
    box the user never filled posts ``''``, and that must mean "keep
    the stored secret", not "store an empty". Empty with nothing
    stored still passes through — an optional secret legitimately
    unset — so create-style bodies are unaffected.

    Non-secret fields are walked for nested dicts (``env``) but
    never altered. ``None`` is not a mask, so a null under a secret
    key stays null (the profile tool uses null to DELETE an env
    key).

    The input is never mutated; a corrected copy is returned. Keys
    inside an ``env`` dict are judged with :func:`is_secret_env_key`
    — the mirror of :func:`redact`'s env scoping, so a masked
    ``MY_PROVIDER_KEY`` echo is restored exactly like an
    ``ANTHROPIC_API_KEY`` one.
    """
    if isinstance(incoming, dict):
        stored_map = stored if isinstance(stored, dict) else {}
        out = {}
        for key, value in incoming.items():
            stored_value = stored_map.get(key)
            classify = is_secret_env_key if env_scope else is_secret_key
            if isinstance(key, str) and classify(key):
                if is_mask(value):
                    if stored_value is None or stored_value == '':
                        raise ToolError(
                            f'{key} arrives masked but no stored '
                            'secret exists to keep — send the real '
                            'secret or omit the field',
                            guide=GUIDE_TROUBLESHOOTING,
                        )
                    out[key] = stored_value
                elif (
                    empty_stays
                    and value == ''
                    and stored_value
                    not in (
                        None,
                        '',
                    )
                ):
                    out[key] = stored_value
                else:
                    out[key] = value
            else:
                out[key] = restore_masked(
                    value,
                    stored_value,
                    env_scope=key == _ENV_KEY,
                    empty_stays=empty_stays,
                )
        return out
    if isinstance(incoming, list):
        stored_list = stored if isinstance(stored, list) else []
        return [
            restore_masked(
                item,
                stored_list[i] if i < len(stored_list) else None,
                env_scope=env_scope,
                empty_stays=empty_stays,
            )
            for i, item in enumerate(incoming)
        ]
    return incoming
