"""`vibe-seller upgrade`: prepare everything the new version needs, then
switch to it from local files only.

The rule pip follows for a package, applied to the whole install: a
version is switched to only once ALL it needs is ready — the package in
the uv cache, its Chromium, its Claude Code CLI
(``pip_update.prepare_steps``, the same list the in-app update runs).
Any one that cannot be prepared stops the upgrade with the installed
version untouched. The in-app update runs the switch half alone, in its
detached helper (``--prepared``).

Out of ``app/cli.py`` because it needs ``app.pip_update``, which loads
the app's config: ``app/cli.py`` imports it by name only when this
subcommand runs. Everything here is imported BEFORE the switch, so the
OLD process never loads the NEW version's modules half-way.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from packaging.version import Version

from app import claude_cli_install, cli, pip_update, upstream, uv_tool
from app.release_channel import (
    best_upgrade,
    channel_of,
    is_newer,
    offered_versions,
)


def upgrade_target(args: argparse.Namespace, current: str) -> str | None:
    """The version ``vibe-seller upgrade`` moves to, or None when there
    is nothing newer; raises when that cannot be learnt.

    ``--version`` names it. Stable: the newest stable build the index
    offers (``vibe-seller@latest`` through uv, so a mirror or find-links
    source answers, as ``uv tool upgrade`` would; never a pre-release).
    Nightly (a nightly install, or ``--nightly``): the update popup's
    pick; ``--stable`` leaves it for the newest stable. The target is
    installed by exact version, receipt left unpinned (``app/uv_tool.py``)
    — a pre-release allowed for vibe-seller alone, never `--prerelease
    allow`, which once dragged in an apscheduler 4.0 alpha (install.sh).
    """
    exact = (getattr(args, 'target_version', None) or '').strip()
    if exact:
        return exact
    stable = bool(getattr(args, 'stable', False))
    nightly = not stable and (
        bool(getattr(args, 'nightly', False))
        or channel_of(current) == 'nightly'
    )
    if not nightly and not stable:
        latest = pip_update.latest_on_index()
        return latest if is_newer(latest, current) else None
    versions = cli._pypi_versions()
    if stable:
        # Even below a nightly of the next version: leaving the channel
        # is what was asked.
        target = max(
            offered_versions(versions, 'stable'), key=Version, default=None
        )
        return target if target != current else None
    # `--nightly` from a stable install: pick as if already nightly.
    return best_upgrade(versions, current, channel='nightly')


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Prepare ALL the new version needs (``pip_update.prepare_steps``:
    package, Chromium, Claude Code CLI), then switch from local files
    (:func:`_switch`); a failed prepare leaves the install untouched. The
    in-app update runs the switch alone in its helper (``--prepared``).
    """
    if getattr(args, 'test_pypi', False):
        return _upgrade_from_test_pypi(args.target_version)
    if not uv_tool.has_uv():
        print(
            '`vibe-seller upgrade` needs uv on PATH (install.sh sets it '
            'up). Reinstall with install.sh to get updates.',
            file=sys.stderr,
        )
        return 1
    current = cli._resolve_version()
    try:
        target = upgrade_target(args, current)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(
            f'Could not find the version to upgrade to: {exc}', file=sys.stderr
        )
        return 1
    if target is None:
        print(f'vibe-seller {current} is already up to date.')
        return 0
    return _upgrade_to(
        target, current, prepared=bool(getattr(args, 'prepared', False))
    )


def _upgrade_to(target: str, current: str, *, prepared: bool) -> int:
    """Prepare *target* (unless the update check already did), then
    switch. Everything this needs is imported here, BEFORE the switch:
    once the package is replaced, a late import would load the NEW
    version's modules into this OLD process."""
    home = cli._vibe_home()
    if not prepared:
        print(
            f'==> preparing vibe-seller {target}: the package, its browser '
            f'and its Claude Code CLI (vibe-seller {current} stays '
            'installed until all three are ready)',
            flush=True,
        )
        for step, call in pip_update.prepare_steps(target, home, stream=True):
            print(f'==> {step}', flush=True)
            try:
                call()
            except (pip_update.PrefetchError, OSError) as exc:
                print(
                    f'Could not {step}: {exc}\nNothing was changed — '
                    f'vibe-seller {current} is still installed. Fix the '
                    'cause and run `vibe-seller upgrade` again.',
                    file=sys.stderr,
                )
                return 1
    python = pip_update.prefetch_python()
    return _switch(target, current, home, python, keep_previous=prepared)


def _switch(
    target: str, current: str, home: Path, python: str, *, keep_previous: bool
) -> int:
    """Move the install onto *target* from prepared files only.

    The package installs ``--offline`` from the uv cache, with the
    interpreter the prepare resolved it for; the Claude Code CLI is
    renamed into place from its staging directory; Chromium is already
    in Playwright's own directory, where the prepare installed it. The
    staged CLI is checked FIRST, so a missing piece fails before
    anything changed. The replaced CLI is dropped at the end unless
    *keep_previous*: the apply helper drops it, or restores it on a
    rollback.
    """
    stage = claude_cli_install.stage_dir(home, target)
    cli_ready = claude_cli_install.is_prepared(stage)
    if not cli_ready and shutil.which('npm'):
        print(
            f'The Claude Code CLI of vibe-seller {target} is not prepared '
            f'(nothing usable in {stage}). Nothing was changed — run '
            '`vibe-seller upgrade` to prepare it.',
            file=sys.stderr,
        )
        return 1
    print(f'==> switching to vibe-seller {target}', flush=True)
    rc = uv_tool.install_exactly(target, offline=True, python=python)
    if rc != 0:
        print(
            f'Installing vibe-seller {target} from the prepared files '
            f'failed ({rc}).',
            file=sys.stderr,
        )
        return rc
    if cli_ready:
        print('==> putting its Claude Code CLI in place', flush=True)
        try:
            rc = claude_cli_install.put_in_place(home, stage)
        except OSError as exc:
            print(f'Could not move the Claude Code CLI: {exc}', file=sys.stderr)
            rc = 1
        if rc != 0:
            return rc
    # The running server restarts ITSELF onto the new install
    # (app/upgrade_restart.py); this only waits for it and says what
    # happened, so the upgrade doesn't look finished while the old code
    # is still serving.
    rc = cli._await_servers_upgraded(current)
    if rc == 0 and not keep_previous:
        previous = claude_cli_install.previous_dir(home)
        shutil.rmtree(previous, ignore_errors=True)
    return rc


def _upgrade_from_test_pypi(version: str | None) -> int:
    """Replace the current install with a specific TestPyPI wheel.

    Release-candidate testing path — mirrors ``install.sh --test-pypi
    --version``. TestPyPI hosts only this project and its wheels are
    dev-versioned, so (like install.sh) we download the wheel by exact
    version and offer it to uv as a find-links source, letting
    dependencies resolve from real PyPI. From there it is an ordinary
    exact upgrade: prepared first, then switched. Requires ``uv`` and an
    explicit version.
    """
    if not version:
        print(
            'vibe-seller upgrade --test-pypi requires --version <ver>',
            file=sys.stderr,
        )
        return 2
    if not shutil.which('uv'):
        print(
            'vibe-seller upgrade --test-pypi requires uv on PATH',
            file=sys.stderr,
        )
        return 2
    meta_url = f'https://test.pypi.org/pypi/vibe-seller/{version}/json'
    try:
        with upstream.urlopen(meta_url, timeout=30) as resp:
            meta = json.loads(resp.read().decode())
        wheel_url = next(
            u['url'] for u in meta['urls'] if u['packagetype'] == 'bdist_wheel'
        )
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        print(
            f'no TestPyPI wheel for vibe-seller=={version}: {exc}',
            file=sys.stderr,
        )
        return 1
    # Keep the wheel's real filename — uv reads name/version/tags from it.
    tmp_dir = tempfile.mkdtemp(prefix='vibe-seller-wheel-')
    wheel_path = os.path.join(tmp_dir, os.path.basename(wheel_url))
    try:
        with (
            upstream.urlopen(wheel_url, timeout=300) as resp,
            open(wheel_path, 'wb') as f,
        ):
            shutil.copyfileobj(resp, f)
        # uv reads UV_FIND_LINKS in every command the upgrade runs (the
        # prepare's `uv tool run` and the offline switch alike).
        links = os.environ.get('UV_FIND_LINKS') or ''
        os.environ['UV_FIND_LINKS'] = ','.join(p for p in (tmp_dir, links) if p)
        try:
            return _upgrade_to(version, cli._resolve_version(), prepared=False)
        finally:
            if links:
                os.environ['UV_FIND_LINKS'] = links
            else:
                os.environ.pop('UV_FIND_LINKS', None)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
