"""Make sure the project-local Claude Code CLI can actually run.

``@anthropic-ai/claude-code`` ships a stub at ``bin/claude.exe``; its
``postinstall`` (``install.cjs``) puts the platform's native binary in
its place. Newer npm refuses unapproved install scripts by default
("not yet covered by allowScripts") and still exits 0, so an install
looked done while every agent call would fail with "claude native
binary not installed". ``finish`` runs the package's own install step
explicitly when the CLI does not answer, and reports a CLI that still
does not answer instead of passing it.

Where the package comes from: the shared source layer decides
(``app/download_sources.py``) — the npm registry the user configured,
if any, alone; otherwise the quicker of the public registry and
npmmirror (a mainland mirror that keeps up with it), and a failed
install is tried once more against the other — from mainland China
the public registry is often the slow one.

An update PREPARES the CLI before it switches anything
(:func:`prepare`, run by the target release while the old one keeps
serving): the whole npm install — package, the platform binary from its
optionalDependencies, and the ``install.cjs`` step, which only links
that binary into place and downloads nothing — lands in a staging
directory under ``<VIBE_HOME>/updates/claude-cli/<version>/`` and is
proven to run there. The switch (:func:`put_in_place`) then only renames
local directories: no npm, no network.

Used by ``vibe-seller upgrade`` (``app/cli.py``) and the in-app update
(``app/pip_update.py``); ``install.sh`` does the same for a fresh
install.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from app import bundle, download_sources
from app.system_proxy import checked_download_env, npm_target

PACKAGE = ('@anthropic-ai', 'claude-code')
NPM_NAME = '/'.join(PACKAGE)

#: One ``npm install`` attempt against one registry. The prepare runs
#: inside the update check's own bound; this keeps a stalled npm from
#: outliving it as an orphan.
NPM_TIMEOUT_SECONDS = 400.0
#: ``node install.cjs`` only links (or copies) a binary already on disk.
LINK_TIMEOUT_SECONDS = 300.0
#: What a finished staging directory carries, so a later check can tell
#: a complete prepare from one that was cut off half-way.
PREPARED_MARKER = 'prepared.json'


def download_env(registry: str | None = None) -> dict[str, str]:
    """``env=`` for the ``npm install`` that fetches Claude Code: the
    proxy, only when it is alive and reaches the registry."""
    return checked_download_env((registry or npm_target(),))


def registries() -> list[str]:
    """The registries to install from, in order (see module doc): the
    shared source layer's choice (``app/download_sources.py``). A
    registry the user chose is the only one; with extra sources
    switched off (VIBE_SELLER_MIRROR=off, the test suite) so is the
    default — the plain `npm install` this replaced."""
    return download_sources.npm_registries()


def install(cmd: list[str], timeout: float | None = None) -> int:
    """Run the ``npm install`` *cmd* against each registry in turn until
    one succeeds; the last exit code otherwise (124 for an attempt that
    ran past *timeout*)."""
    rc = 1
    regs = registries()
    for i, reg in enumerate(regs):
        # One registry is npm's own choice: the command as given.
        argv = [*cmd, '--registry', reg] if len(regs) > 1 else cmd
        print(f'==> {" ".join(argv)}', flush=True)
        try:
            rc = subprocess.run(
                argv, env=download_env(reg), timeout=timeout
            ).returncode
        except subprocess.TimeoutExpired:
            print(f'npm install from {reg} timed out after {timeout:.0f}s')
            rc = 124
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
        try:
            subprocess.run(
                [node, 'install.cjs'],
                cwd=str(package),
                timeout=LINK_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            pass
        if runs(cli):
            return 0
    print(
        f'Claude Code CLI is installed at {cli} but does not run. '
        f'Run `node install.cjs` in {package}, or reinstall with npm '
        'install scripts allowed.',
        file=sys.stderr,
    )
    return 1


# ── prepare (network, nothing switched) and put in place (local) ─────


def npm_install_argv(prefix: Path, spec: str) -> list[str] | None:
    """The ``npm install`` that puts *spec* under *prefix*, or None
    without npm (the Windows installer bundles its own ``claude.exe``)."""
    npm = shutil.which('npm')
    if not npm:
        return None
    return [npm, 'install', '--prefix', str(prefix), '--no-save', spec]


def stage_dir(home: Path, version: str) -> Path:
    """Where the Claude Code CLI of vibe-seller *version* is prepared."""
    return home / 'updates' / 'claude-cli' / version


def is_prepared(stage: Path) -> bool:
    """A staging directory whose prepare finished and whose CLI runs."""
    return (stage / PREPARED_MARKER).is_file() and runs(binary(stage))


def prepared_spec(stage: Path) -> str | None:
    """The npm spec a finished prepare recorded in *stage*, if any."""
    try:
        doc = json.loads((stage / PREPARED_MARKER).read_text('utf-8'))
    except (OSError, ValueError):
        return None
    return doc.get('spec') if isinstance(doc, dict) else None


def prepare(stage: Path) -> int:
    """Install THIS release's pinned CLI into *stage*; 0 when it runs.

    Run by the target release (``vibe-seller prepare-claude-cli``), so
    the pin is the target's own ``app/bundle_pins.json``. Nothing the
    running install uses is touched. The install goes to a sibling
    directory first and is renamed into *stage* only once it runs, so a
    prepare cut off half-way never looks finished. Older stagings (an
    earlier offer) are removed: each one is a few hundred MB.
    """
    spec = f'{NPM_NAME}@{bundle.pinned_claude_version()}'
    if prepared_spec(stage) == spec and is_prepared(stage):
        print(f'{spec} is already prepared in {stage}')
        return 0
    parent = stage.parent
    parent.mkdir(parents=True, exist_ok=True)
    for old in parent.iterdir():
        mine = old.name == stage.name or old.name.startswith(f'.{stage.name}.')
        if not mine:
            shutil.rmtree(old, ignore_errors=True)
    work = parent / f'.{stage.name}.{os.getpid()}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    cmd = npm_install_argv(work, spec)
    if cmd is None:
        shutil.rmtree(work, ignore_errors=True)
        print('npm not found — no Claude Code CLI to prepare.')
        return 0
    rc = install(cmd, timeout=NPM_TIMEOUT_SECONDS)
    if rc == 0:
        rc = finish(work)
    if rc != 0:
        shutil.rmtree(work, ignore_errors=True)
        print(f'Could not prepare {spec}.', file=sys.stderr)
        return rc
    (work / PREPARED_MARKER).write_text(
        json.dumps({'spec': spec}), encoding='utf-8'
    )
    shutil.rmtree(stage, ignore_errors=True)
    work.rename(stage)
    print(f'Prepared {spec} in {stage}')
    return 0


#: Where the switch keeps the CLI it replaced, until the new version is
#: known to be healthy (the apply helper restores it on a rollback and
#: drops it on success; a manual upgrade drops it once it finished).
PREVIOUS_NAME = 'node_modules.previous'


def previous_dir(home: Path) -> Path:
    """The replaced CLI, kept beside the live one."""
    return home / PREVIOUS_NAME


def put_in_place(home: Path, stage: Path) -> int:
    """Make the CLI prepared in *stage* the one under *home*. Local only.

    ``<home>/node_modules`` holds nothing but this CLI (it is installed
    there with ``--prefix``, by ``install.sh`` and by every upgrade), so
    the switch is two renames on one file system: the running install
    aside, the prepared one in. A running agent keeps the binary it
    already opened. The replaced install is KEPT as
    :func:`previous_dir`: a rollback of this update must bring it back
    with the old package, so dropping it is the caller's decision, made
    only once the new version is healthy.
    """
    src = stage / 'node_modules'
    dst = home / 'node_modules'
    old = previous_dir(home)
    shutil.rmtree(old, ignore_errors=True)
    if dst.exists():
        dst.rename(old)
    try:
        src.rename(dst)
    except OSError:
        if old.exists():
            old.rename(dst)
        raise
    shutil.rmtree(stage, ignore_errors=True)
    if runs(binary(home)):
        return 0
    print(
        f'The Claude Code CLI moved into {home} does not run.',
        file=sys.stderr,
    )
    return 1
