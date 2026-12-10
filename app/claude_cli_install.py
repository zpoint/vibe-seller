"""Make sure the project-local Claude Code CLI can actually run.

``@anthropic-ai/claude-code`` ships a stub at ``bin/claude.exe``; its
``postinstall`` (``install.cjs``) puts the platform's native binary in
its place. Newer npm refuses unapproved install scripts by default
("not yet covered by allowScripts") and still exits 0, so an install
looked done while every agent call would fail with "claude native
binary not installed". ``finish`` runs the package's own install step
explicitly when the CLI does not answer, and reports a CLI that still
does not answer instead of passing it.

Where the package comes from: the npm registry the user configured,
if any, alone. Otherwise both the public registry and npmmirror (a
mainland mirror that keeps up with it) are timed with one small read,
the install runs against the quicker one, and a failed install is
tried once more against the other — from mainland China the public
registry is often the slow one.

Used by ``vibe-seller upgrade`` (``app/cli.py``); ``install.sh`` does
the same for a fresh install.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

from app import upstream
from app.system_proxy import NPM, checked_download_env, npm_target

PACKAGE = ('@anthropic-ai', 'claude-code')
NPMMIRROR = 'https://registry.npmmirror.com/'


def download_env(registry: str | None = None) -> dict[str, str]:
    """``env=`` for the ``npm install`` that fetches Claude Code: the
    proxy, only when it is alive and reaches the registry."""
    return checked_download_env((registry or npm_target(),))


def registries() -> list[str]:
    """The registries to install from, in order (see module doc)."""
    configured = npm_target()
    # A registry the user chose is the only one; with extra sources
    # switched off (VIBE_SELLER_MIRROR=off, the test suite) so is the
    # default — the plain `npm install` this replaced.
    if (
        configured.rstrip('/') != NPM.rstrip('/')
        or upstream.mirror_base() is None
    ):
        return [configured]
    probe = '/'.join(PACKAGE) + '/latest'
    ranked = upstream.rank(
        [f'{NPM}{probe}', f'{NPMMIRROR}{probe}'],
        probe_bytes=64 * 1024,
        timeout=10,
    )
    return [u[: -len(probe)] for u in ranked]


def install(cmd: list[str]) -> int:
    """Run the ``npm install`` *cmd* against each registry in turn until
    one succeeds; the last exit code otherwise."""
    rc = 1
    regs = registries()
    for i, reg in enumerate(regs):
        # One registry is npm's own choice: the command as given.
        argv = [*cmd, '--registry', reg] if len(regs) > 1 else cmd
        print(f'==> {" ".join(argv)}')
        rc = subprocess.run(argv, env=download_env(reg)).returncode
        if rc == 0:
            return 0
        if i < len(regs) - 1:
            print(f'npm install from {reg} failed; trying {regs[i + 1]}')
    return rc


def binary(home: Path) -> Path:
    """The npm shim every agent task resolves first."""
    name = 'claude.cmd' if os.name == 'nt' else 'claude'
    return home / 'node_modules' / '.bin' / name


def runs(cli: Path) -> bool:
    """Whether the installed CLI answers ``--version``."""
    try:
        done = subprocess.run(
            [str(cli), '--version'],
            capture_output=True,
            text=True,
            timeout=60,
            encoding='utf-8',
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def finish(home: Path) -> int:
    """0 when the CLI under *home* runs (after its install step if
    npm skipped it), else 1 with what to do printed."""
    cli = binary(home)
    if runs(cli):
        return 0
    package = home.joinpath('node_modules', *PACKAGE)
    node = shutil.which('node')
    if node and (package / 'install.cjs').is_file():
        print(
            "==> npm skipped Claude Code's install step; running it: "
            f'node install.cjs (in {package})'
        )
        # Local only: it links the binary npm already fetched with the
        # package's optionalDependencies; no download to route.
        subprocess.run([node, 'install.cjs'], cwd=str(package))
        if runs(cli):
            return 0
    print(
        f'Claude Code CLI is installed at {cli} but does not run. '
        f'Run `node install.cjs` in {package}, or reinstall with npm '
        'install scripts allowed.',
        file=sys.stderr,
    )
    return 1
