"""Resolve the floating bundle pins (Claude Code CLI, Playwright) for a build.

The repo leaves both at ``latest`` (``app/bundle_pins.json``) and
``playwright`` bare in ``pyproject.toml``. A build calls this once,
before it builds anything, and every artifact it produces then carries
the same exact versions: the wheel requires ``playwright==X`` and ships
a manifest naming the claude CLI, and the installer bundles that claude
and the Chromium of that Playwright (``app/bundle.py``).

Which version each pin gets, first match wins:

1. ``--claude`` / ``--playwright``;
2. ``BUNDLE_CLAUDE_VERSION`` / ``BUNDLE_PLAYWRIGHT_VERSION`` — what CI
   sets from a workflow input or repository variable;
3. a version the tree already carries (a build step that runs after a
   workflow resolved the tree keeps that answer);
4. by default, the version the last stable release bundled, read from
   its ``bundle.json``: a light release ships the same runtime, so it
   reaches Windows installs as a pip update that applies itself. The
   run then says whether the fingerprint really matches;
5. only with ``--full-upgrade`` / ``BUNDLE_FULL_UPGRADE=true``: the
   newest release, npm's ``latest`` tag for ``@anthropic-ai/claude-code``
   (what the official installer serves) and PyPI's newest
   ``playwright``.

``latest`` or an empty value at steps 1–2 means "no override".

    python scripts/resolve_bundle_pins.py
    python scripts/resolve_bundle_pins.py --claude 2.1.323

Prints the result; with ``GITHUB_OUTPUT`` set it also writes
``claude=`` / ``playwright=`` outputs, so a release resolves once and
hands the same answer to every job that builds. Exit 2 when a version
cannot be resolved or is malformed — a build must not guess.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import bundle  # noqa: E402 — the repo root goes on sys.path above

NPM_LATEST = 'https://registry.npmjs.org/@anthropic-ai%2fclaude-code/latest'
PYPI_PLAYWRIGHT = 'https://pypi.org/pypi/playwright/json'


def _get_json(url: str) -> dict:
    last: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except (OSError, ValueError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f'could not read {url}: {last}')


def newest(name: str) -> str:
    if name == 'claude_code':
        return str(_get_json(NPM_LATEST)['version'])
    return str(_get_json(PYPI_PLAYWRIGHT)['info']['version'])


# A light release keeps the previous release's bundle, and that is the
# default. A release that bundles the same claude and Playwright as the
# last stable one (and changes nothing else the installer lays down) has
# the same fingerprint, so a Windows install takes it as a pip update and
# applies it by itself when idle (app/bundle.py) instead of asking for
# the ~700 MB installer. A full upgrade takes the newest releases.
FULL_UPGRADE_ENV = 'BUNDLE_FULL_UPGRADE'
DEFAULT_REPO = 'zpoint/vibe-seller'
# ``releases/latest`` is the newest published non-prerelease: a nightly
# (a prerelease) or a draft is never the bundle a stable release keeps.
PREVIOUS_BUNDLE = (
    'https://github.com/{repo}/releases/latest/download/'
    f'{bundle.BUNDLE_ASSET_NAME}'
)


def full_upgrade(flag: bool, env: dict[str, str]) -> bool:
    """Whether this build takes the newest claude / Playwright instead
    of keeping the previous release's."""
    if flag:
        return True
    value = (env.get(FULL_UPGRADE_ENV) or '').strip().lower()
    return value in ('1', 'true', 'yes')


def previous_bundle(env: dict[str, str], fetch=None) -> dict:
    """The last stable release's ``bundle.json``, its floating pins
    checked. Raises when it cannot be read or names no version: a build
    told to keep the bundle must not quietly take the newest instead."""
    repo = env.get('GITHUB_REPOSITORY') or DEFAULT_REPO
    doc = (fetch or _get_json)(PREVIOUS_BUNDLE.format(repo=repo))
    try:
        for name in bundle.FLOATING_PINS:
            bundle.checked_version(name, str(doc['pins'][name]['version']))
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            f'the previous release bundle names no {exc} version'
        ) from exc
    return doc


def _override(value: str | None) -> str | None:
    value = (value or '').strip()
    return None if value in ('', bundle.LATEST) else value


def choose(
    name: str,
    arg: str | None,
    env: dict[str, str],
    current: str,
    fetch=newest,
    previous=None,
) -> tuple[str, str]:
    """``(version, where it came from)`` for one floating pin.

    *previous* reads the last release's bundle (a zero-argument
    callable), or is ``None`` in a full upgrade. It is only called when
    nothing named a version and the tree is not resolved yet, so a build
    handed exact versions never reaches GitHub."""
    explicit = _override(arg)
    if explicit:
        return bundle.checked_version(name, explicit), 'argument'
    from_env = _override(env.get(bundle.PIN_ENV[name]))
    if from_env:
        return (
            bundle.checked_version(name, from_env),
            bundle.PIN_ENV[name],
        )
    if current not in ('', bundle.LATEST):
        return bundle.checked_version(name, current), 'already resolved'
    if previous is not None:
        doc = previous()
        kept = str(doc['pins'][name]['version'])
        return (
            bundle.checked_version(name, kept),
            f'kept from {doc.get("version", "the previous release")}',
        )
    return bundle.checked_version(name, fetch(name)), 'newest release'


def bundle_differences(previous: dict, candidate: dict) -> list[str]:
    """What makes *candidate*'s fingerprint differ from *previous*'s:
    each differing pin and installer file, by name."""
    diffs = []
    old_pins, new_pins = previous.get('pins', {}), candidate['pins']
    for key in sorted(set(old_pins) | set(new_pins)):
        if key != 'format' and old_pins.get(key) != new_pins.get(key):
            diffs.append(f'pin {key}')
    old_files, new_files = previous.get('files', {}), candidate['files']
    for key in sorted(set(old_files) | set(new_files)):
        if old_files.get(key) != new_files.get(key):
            diffs.append(f'file {key}')
    if not diffs and previous.get('fingerprint') != candidate['fingerprint']:
        diffs.append('fingerprint format')
    return diffs


def report_kept_bundle(previous: dict, root: Path) -> bool:
    """Say whether the stamped tree bundles what *previous* did.

    Keeping the two floating pins is not the whole fingerprint: a change
    to the other pins or to an installer file still moves it, and then
    Windows takes the installer anyway. That is the release's call, so
    it is a warning on the run, not a failure."""
    candidate = bundle.bundle_document('candidate', root)
    label = previous.get('version', 'the previous release')
    if candidate['fingerprint'] == previous.get('fingerprint'):
        print(
            f'bundle kept: same fingerprint as {label}; '
            'Windows installs take this release as a pip update'
        )
        return True
    diffs = ', '.join(bundle_differences(previous, candidate))
    print(
        f'::warning::bundle not kept: the fingerprint differs from '
        f'{label} ({diffs}); Windows installs will need the installer'
    )
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--claude', help='exact Claude Code CLI version')
    parser.add_argument('--playwright', help='exact Playwright version')
    parser.add_argument(
        '--root',
        type=Path,
        default=bundle.repo_root(),
        help='the tree to stamp (default: this checkout)',
    )
    parser.add_argument(
        '--full-upgrade',
        action='store_true',
        help=(
            'take the newest claude / Playwright instead of keeping the '
            f"last stable release's (also {FULL_UPGRADE_ENV}=true)"
        ),
    )
    args = parser.parse_args(argv)
    env = dict(os.environ)
    read: list[dict] = []

    def previous() -> dict:
        if not read:
            read.append(previous_bundle(env))
        return read[0]

    try:
        full = full_upgrade(args.full_upgrade, env)
        pins = bundle.load_pins(args.root)
        chosen: dict[str, str] = {}
        for name, arg in (
            ('claude_code', args.claude),
            ('playwright', args.playwright),
        ):
            current = str(pins[name]['version'])
            version, source = choose(
                name,
                arg,
                env,
                current,
                previous=None if full else previous,
            )
            chosen[name] = version
            print(f'{name} {version} ({source})')
        bundle.stamp_pins(args.root, chosen)
        if read:
            report_kept_bundle(read[0], args.root)
    except (bundle.PinMismatch, RuntimeError, ValueError, OSError) as exc:
        print(f'cannot resolve the bundle pins: {exc}', file=sys.stderr)
        return 2
    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a', encoding='utf-8') as fh:
            fh.write(f'claude={chosen["claude_code"]}\n')
            fh.write(f'playwright={chosen["playwright"]}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
