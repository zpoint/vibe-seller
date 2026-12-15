"""Gate: no bare HTTP clients — every outbound request takes a decided path.

Our users sit behind the GFW with Clash/V2Ray as the OS proxy, or carry
a dead ``HTTPS_PROXY`` left over from an old setup guide. A bare
``httpx.AsyncClient()`` / ``urllib.request.urlopen`` / ``requests``
call reads the env at best (never the OS proxy) and trusts it blindly
at worst — both users break. The convention (CLAUDE.md, "Every outbound
request takes a decided network path"): web fetches go through
``app/system_proxy.py`` (or ``app.update_check.release_client``, which
builds an httpx client on the decision), model endpoints through
``app/ai/model_path.py``.

This file enforces it statically: it AST-scans ``app/`` for HTTP-client
constructions — ``httpx.AsyncClient(...)`` / ``httpx.Client(...)``
(including the ``_factory = httpx.AsyncClient`` alias pattern),
``urllib.request.urlopen(...)`` and any ``requests`` use — outside the
modules that ARE the decided-path plumbing, and outside an explicit,
commented allowlist of loopback-only modules whose traffic must never
depend on a proxy. A new bare client then cannot land silently.

A websocket client is held to the same rule everywhere, allowlisted
modules included: ``websockets.connect(...)`` must name its path with
an explicit ``proxy=`` (``None`` for a local browser or service). Left
out, websockets routes the connection — loopback included — through the
``*_proxy`` env vars and the macOS OS proxy, so even a loopback-only
module's socket ends up at the user's proxy.

Escape hatch: ``# bare-client-ok: <reason>`` on the construction line
(the reason is part of the contract). Nothing is allowlisted by name
beyond the lists below; the gate is only worth having while the count
is zero.

Run standalone:

    python scripts/check_bare_http_clients.py

prints every violation (exit 1) or confirms the tree is clean.
"""

import ast
from dataclasses import dataclass
from pathlib import Path
import re
import sys

# Standalone invocation (``python scripts/check_bare_http_clients.py``)
# needs the repo root on sys.path for the sibling import below; the
# gate test imports this module the way pytest already resolves it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.check_blocking_async import load_app_sources  # noqa: E402


@dataclass(frozen=True)
class Violation:
    """One bare HTTP-client construction."""

    path: str
    line: int
    what: str

    def format(self) -> str:
        return f'{self.path}:{self.line} {self.what}'


# Modules that ARE the decided-path plumbing: they construct clients to
# DECIDE or land the path (system_proxy's own probes, release_client
# itself, model_path's ranked probes, profile_validation's one legacy
# env fallback beside its model-path decision).
_DECIDED_PATH_MODULES = frozenset({
    'app.system_proxy',
    'app.update_check',
    'app.ai.model_path',
    'app.ai.profile_validation',
})

# Loopback-only modules, allowed with a bare (env-free) client because
# their traffic is machine-local and must never depend on the user's
# proxy (mcp_server's internal 127.0.0.1 calls; the Ziniao client's
# local/LAN HTTP API). A remote request from one of these is a design
# smell the reviewer must challenge.
_LOOPBACK_ONLY_MODULES = frozenset({
    'app.mcp_server',
}) | {
    f'app.browser.ziniao_{suffix}'
    for suffix in (
        'startup',
        'utils',
        'launcher',
        'processes',
        'probe',
    )
}

_ALLOWED = _DECIDED_PATH_MODULES | _LOOPBACK_ONLY_MODULES

#: The inline hatch, as a compiled marker like the blocking gate's
#: ``OK_COMMENT`` (the reason after the colon is part of the contract).
HATCH_MARKER = re.compile(r'#\s*bare-client-ok:\s*(?P<reason>.*)')

# httpx client class names as imported (``import httpx`` or
# ``from httpx import AsyncClient``).
_HTTPX_CLIENTS = frozenset({'AsyncClient', 'Client'})
_URLOPEN_NAMES = frozenset({'urlopen'})


def _httpx_constructions(
    tree: ast.AST, imports: dict[str, str]
) -> list[tuple[int, str]]:
    """Lines constructing an httpx client, calls and aliases alike."""
    out: list[tuple[int, str]] = []
    httpx_names = {
        name
        for name, origin in imports.items()
        if origin.startswith('httpx.')
        and origin.split('.')[-1] in _HTTPX_CLIENTS
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in _HTTPX_CLIENTS
                and isinstance(func.value, ast.Name)
                and func.value.id == 'httpx'
            ):
                out.append((node.lineno, f'httpx.{func.attr}(...)'))
            elif isinstance(func, ast.Name) and func.id in httpx_names:
                # ``from httpx import AsyncClient`` — the import map
                # proves the name is httpx's, not a local class.
                out.append((node.lineno, f'{func.id}(...)'))
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            value = node.value
            if (
                isinstance(value, ast.Attribute)
                and value.attr in _HTTPX_CLIENTS
                and isinstance(value.value, ast.Name)
                and value.value.id == 'httpx'
            ):
                what = f'= httpx.{value.attr} (client alias)'
                out.append((node.lineno, what))
            elif isinstance(value, ast.Name) and value.id in httpx_names:
                out.append((node.lineno, f'= {value.id} (client alias)'))
    return out


def _urllib_urlopen_constructions(
    tree: ast.AST, imports: dict[str, str]
) -> list[tuple[int, str]]:
    """``urllib.request.urlopen(...)`` calls (dotted or aliased)."""
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr in _URLOPEN_NAMES
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == 'request'
        ):
            out.append((node.lineno, 'urllib.request.urlopen(...)'))
        elif isinstance(func, ast.Name) and func.id in _URLOPEN_NAMES:
            if imports.get(func.id) == 'urllib.request.urlopen':
                out.append((node.lineno, 'urlopen(...)'))
    return out


def _requests_use(
    tree: ast.AST, imports: dict[str, str]
) -> list[tuple[int, str]]:
    """Any ``requests`` use at all — the project standard is httpx."""
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == 'requests' and 'requests' in imports:
                out.append((node.lineno, f'requests.{node.attr}'))
    return out


def _websocket_connects_without_proxy(
    tree: ast.AST, imports: dict[str, str]
) -> list[tuple[int, str]]:
    """``websockets`` ``connect(...)`` calls that pass no ``proxy=``.

    Matches every spelling: ``websockets.connect``, the dotted
    ``websockets.asyncio.client.connect`` / ``websockets.sync.client
    .connect``, and a ``connect`` imported from any websockets module.
    """
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if any(kw.arg == 'proxy' for kw in node.keywords):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == 'connect':
            root = func.value
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name) and root.id == 'websockets':
                out.append((node.lineno, 'websockets.connect(...) no proxy='))
        elif isinstance(func, ast.Name):
            origin = imports.get(func.id, '')
            if origin.startswith('websockets.') and origin.endswith('.connect'):
                out.append((node.lineno, f'{func.id}(...) no proxy='))
    return out


def _import_map(tree: ast.AST) -> dict[str, str]:
    """Local name -> dotted origin, for ``from x.y import z as w``."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                out[alias.asname or alias.name] = f'{node.module}.{alias.name}'
        elif isinstance(node, ast.Import):
            for alias in node.names:
                out[(alias.asname or alias.name).split('.')[0]] = (
                    alias.asname or alias.name
                )
    return out


def violations_for(dotted: str, source: str, path: str) -> list[Violation]:
    """The bare HTTP-client constructions in one module's source."""
    tree = ast.parse(source)
    imports = _import_map(tree)
    lines = source.splitlines()
    found = _websocket_connects_without_proxy(tree, imports)
    if dotted not in _ALLOWED:
        found += [
            *_httpx_constructions(tree, imports),
            *_urllib_urlopen_constructions(tree, imports),
            *_requests_use(tree, imports),
        ]
    return [
        Violation(path, lineno, what)
        for lineno, what in found
        if not HATCH_MARKER.search(lines[lineno - 1])
    ]


class BareClientChecker:
    """Bare-client analysis over a set of modules.

    ``sources`` maps dotted module name to source text, so the same
    analysis runs on inline snippets (the self-tests) and on the real
    tree (the gate); ``paths`` maps the same keys to display paths.
    """

    def __init__(
        self, sources: dict[str, str], paths: dict[str, str] | None = None
    ):
        self.sources = sources
        self.paths = paths or {
            name: name.replace('.', '/') + '.py' for name in sources
        }

    def violations(self) -> list[Violation]:
        out: list[Violation] = []
        for dotted, source in sorted(self.sources.items()):
            out.extend(violations_for(dotted, source, self.paths[dotted]))
        return out


def all_violations() -> list[Violation]:
    sources, paths = load_app_sources()
    return BareClientChecker(sources, paths).violations()


def main() -> int:
    violations = all_violations()
    for v in violations:
        print(v.format())
    if violations:
        print(
            f'\n{len(violations)} bare HTTP client(s) — route them '
            'through app/system_proxy.py (release_client for httpx), '
            'or app/ai/model_path.py for model endpoints; a websocket '
            'connect names its proxy (proxy=None for a local endpoint)'
        )
        return 1
    print('no bare HTTP clients: every outbound request decides its path')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
