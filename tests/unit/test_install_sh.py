"""Regression tests for the `install.sh` bootstrap installer.

These shell out to the real `install.sh` — they pin invariants that
are only expressible at the script level, not in the Python package.
"""

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest

from tests.fake_pypi_index import FakeIndex, dead_url

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / 'install.sh'

# Infra tools install.sh needs *before* the dependency checks (path
# resolution, checkout detection, platform detection). Deliberately
# excludes the DEPS tools (curl/git/uv/node/pnpm/sqlite3/lsof) — and
# crucially npm/node — so the script runs as if on a fresh machine.
_INFRA_TOOLS = ('dirname', 'grep', 'uname', 'sed', 'awk', 'cut', 'cat', 'tr')


@pytest.mark.unit
def test_check_only_survives_missing_npm(tmp_path):
    """`install.sh --check-only` must not abort with 127 when npm is absent.

    Regression: main()'s best-effort PATH bootstrap ran
    `_npm_bin="$(npm config get prefix ...)/bin"` *before* the DEPS loop
    that installs node/npm. On a fresh machine npm doesn't exist, so the
    command substitution exits 127; `2>/dev/null` hid the message but not
    the status, and `set -e` killed the whole installer right after the
    platform check. `--check-only` shares that pre-DEPS block, so it
    reproduces the bug without installing anything.
    """
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    for tool in _INFRA_TOOLS:
        src = shutil.which(tool)
        if src:
            (fake_bin / tool).symlink_to(src)
    # npm/node must NOT be resolvable — assert the curated PATH is clean.
    fake_home = tmp_path / 'home'
    fake_home.mkdir()

    bash = shutil.which('bash')
    assert bash, 'bash is required to run this test'

    env = {'PATH': str(fake_bin), 'HOME': str(fake_home)}
    assert shutil.which('npm', path=env['PATH']) is None
    assert shutil.which('node', path=env['PATH']) is None

    result = subprocess.run(
        [bash, str(INSTALL_SH), '--check-only'],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )
    combined = result.stdout + result.stderr

    assert result.returncode != 127, (
        'install.sh aborted with 127 — the npm-missing set -e bug. '
        f'stdout={result.stdout!r} stderr={result.stderr!r}'
    )
    # Positive signal that it ran past the crash point through the DEPS
    # loop to the --check-only summary (rather than dying early some
    # other way). With every dep missing it reports them and exits 1.
    assert 'required tool' in combined, (
        'install.sh did not reach the dependency-check summary; '
        f'stdout={result.stdout!r} stderr={result.stderr!r}'
    )


def _run_print_path(tmp_path, extra_bin_files=()):
    """Run `install.sh --print-path` with a curated, uv-free PATH.

    Returns (result, fake_home, emitted_path). `extra_bin_files` is a
    list of (relative_path_under_home, contents) executables to seed —
    e.g. ('.local/bin/uv', '') to place a uv the caller's PATH lacks.
    """
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    for tool in _INFRA_TOOLS:
        src = shutil.which(tool)
        if src:
            (fake_bin / tool).symlink_to(src)
    fake_home = tmp_path / 'home'
    fake_home.mkdir()
    for rel, contents in extra_bin_files:
        dest = fake_home / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(contents or '#!/bin/sh\n', encoding='utf-8')
        dest.chmod(0o755)

    bash = shutil.which('bash')
    assert bash, 'bash is required to run this test'
    env = {'PATH': str(fake_bin), 'HOME': str(fake_home)}
    # uv must NOT be on the caller's PATH — that is the whole point.
    assert shutil.which('uv', path=env['PATH']) is None

    result = subprocess.run(
        [bash, str(INSTALL_SH), '--print-path'],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )
    return result, fake_home, result.stdout


@pytest.mark.unit
def test_print_path_makes_local_uv_resolvable(tmp_path):
    """`--print-path` must emit a PATH on which a ~/.local/bin uv resolves.

    Regression (izz-mac): uv installs to ~/.local/bin, which a login
    shell may not have on PATH. `install.sh --check-only` passed anyway
    because it bootstraps that dir into its *own* process; that export
    died with the subprocess, so start.sh's `env … uv run …` failed with
    `env: uv: No such file`. The fix makes install.sh the single source
    of truth via `--print-path`, and start.sh adopts it — so the PATH
    the check validated and the PATH the launch uses are identical.
    """
    result, fake_home, emitted = _run_print_path(
        tmp_path, extra_bin_files=[('.local/bin/uv', '#!/bin/sh\n')]
    )

    assert result.returncode == 0, (
        f'--print-path failed: stdout={result.stdout!r} '
        f'stderr={result.stderr!r}'
    )
    emitted_path = emitted.strip()
    assert emitted_path, 'nothing printed'
    # The decisive assertion: uv is now findable on the emitted PATH,
    # resolving to the one under the fake HOME's ~/.local/bin. Resolved
    # over the sandbox's own dirs: install.sh also puts the HOST's
    # Homebrew bin first on purpose, and a host with a brew uv there
    # (any Mac developer box) would shadow the one this test planted.
    sandbox_path = os.pathsep.join(
        d for d in emitted_path.split(os.pathsep) if d.startswith(str(tmp_path))
    )
    resolved = shutil.which('uv', path=sandbox_path)
    assert resolved == str(fake_home / '.local' / 'bin' / 'uv'), (
        f'uv not resolvable on emitted PATH; resolved={resolved!r} '
        f'emitted={emitted_path!r}'
    )


@pytest.mark.unit
def test_print_path_has_no_install_side_effects(tmp_path):
    """`--print-path` is a pure query: one PATH line, no install output.

    It must exit before the clone bootstrap, sudo, and dependency
    install — so it prints exactly the PATH and none of the installer's
    `==>`/`[ok]` chatter (which would corrupt the value start.sh
    captures via command substitution).
    """
    result, _fake_home, emitted = _run_print_path(tmp_path)

    assert result.returncode == 0, (
        f'--print-path failed: stderr={result.stderr!r}'
    )
    combined = result.stdout + result.stderr
    for noise in ('[ok]', '==>', '[error]', 'sudo'):
        assert noise not in combined, (
            f'--print-path leaked installer output ({noise!r}): {combined!r}'
        )
    # A PATH is a single line — no trailing newline chatter beyond it.
    assert emitted.strip().count('\n') == 0, (
        f'--print-path emitted more than one line: {emitted!r}'
    )


@pytest.mark.unit
def test_start_sh_derives_path_from_install_print_path():
    """start.sh must resolve tools via `install.sh --print-path`.

    Static guard: the wiring that closes the check-vs-run PATH gap must
    run before start.sh invokes uv, and must not be silently dropped.
    """
    start_sh = (REPO_ROOT / 'start.sh').read_text(encoding='utf-8')
    assert '--print-path' in start_sh, (
        'start.sh no longer asks install.sh for its canonical PATH'
    )
    bootstrap_at = start_sh.index('--print-path')
    # `uv run python` is the actual server launch; plain `uv run` also
    # appears in the bootstrap comment, so match the launch specifically.
    launch_at = start_sh.index('uv run python')
    assert bootstrap_at < launch_at, (
        'start.sh must set PATH via --print-path *before* it runs uv'
    )


# -- Playwright Chromium download source (official CDN vs mirror) ------
#
# install.sh measures cdn.playwright.dev against npmmirror before
# `playwright install chromium` and uses the faster one. The invariant
# that matters: a mirror is only ever picked when it carries EVERY file
# this Playwright version will fetch — the mirror's path layout has
# changed across Playwright versions (1.58 404s there, 1.63 doesn't),
# and a half-matching mirror would fail mid-install. Fakes stand in for
# `playwright` and `curl` so these run offline and deterministically.

_MIRROR = 'https://cdn.npmmirror.com/binaries/playwright'

_FAKE_PLAYWRIGHT = r"""#!/usr/bin/env bash
echo "${PLAYWRIGHT_DOWNLOAD_HOST:-}|$*" >> "$FAKE_LOG"
if [[ "$*" == *--dry-run* ]]; then
  h=${PLAYWRIGHT_DOWNLOAD_HOST:-https://cdn.playwright.dev}
  echo "  Download url:        $h/builds/cft/1/linux64/chrome-linux64.zip"
  echo "  Download url:        $h/builds/ffmpeg/1/ffmpeg-linux.zip"
  exit 0
fi
if [ -n "${FAKE_INSTALL_FAILS_FOR:-}" ] && \
   [ "${PLAYWRIGHT_DOWNLOAD_HOST:-}" = "$FAKE_INSTALL_FAILS_FOR" ]; then
  exit 1
fi
exit 0
"""

# HEAD (-sIL) prints a status code; a ranged GET prints "code speed".
# FAKE_404 / FAKE_DOWN are URL substrings that 404 / don't answer.
_FAKE_CURL = r"""#!/usr/bin/env bash
echo "curl $*" >> "$FAKE_LOG"
url="${@: -1}"
code=200
if [ -n "${FAKE_DOWN:-}" ] && [[ "$url" == *"$FAKE_DOWN"* ]]; then
  code=000
elif [ -n "${FAKE_404:-}" ] && [[ "$url" == *"$FAKE_404"* ]]; then
  code=404
fi
for a in "$@"; do
  if [ "$a" = -sIL ]; then printf '%s' "$code"; exit 0; fi
done
if [ "$code" = 000 ]; then printf '000 0'; exit 28; fi
if [[ "$url" == *npmmirror* ]]; then speed=$FAKE_MIRROR_SPEED
else speed=$FAKE_OFFICIAL_SPEED; fi
printf '206 %s.000' "$speed"
"""


def _run_pw_source(tmp_path, call, **env):
    """Source install.sh (without running main) and run `call`.

    Returns (completed process, list of logged fake invocations).
    """
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir(exist_ok=True)
    for name, body in (('playwright', _FAKE_PLAYWRIGHT), ('curl', _FAKE_CURL)):
        p = fake_bin / name
        p.write_text(body, encoding='utf-8')
        p.chmod(0o755)
    log = tmp_path / 'calls.log'
    log.write_text('', encoding='utf-8')
    full_env = {
        'PATH': f'{fake_bin}:/usr/bin:/bin',
        'HOME': str(tmp_path),
        'FAKE_LOG': str(log),
        'PW': str(fake_bin / 'playwright'),
        'VIBE_SELLER_INSTALL_SH_NO_MAIN': '1',
        'FAKE_OFFICIAL_SPEED': '1000000',
        'FAKE_MIRROR_SPEED': '1000000',
        **env,
    }
    result = subprocess.run(
        [
            shutil.which('bash'),
            '-c',
            f'source "{INSTALL_SH}"; OS=macos; {call}',
        ],
        env=full_env,
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )
    return result, log.read_text(encoding='utf-8').splitlines()


def _picked(tmp_path, **env):
    result, _ = _run_pw_source(
        tmp_path, 'echo "PICKED=[$(_pick_playwright_host "$PW")]"', **env
    )
    assert result.returncode == 0, result.stderr
    line = [x for x in result.stdout.splitlines() if x.startswith('PICKED=')]
    assert line, result.stdout
    return line[-1][len('PICKED=[') : -1]


@pytest.mark.unit
def test_pw_source_picks_faster_mirror(tmp_path):
    assert (
        _picked(
            tmp_path,
            FAKE_OFFICIAL_SPEED='1000000',
            FAKE_MIRROR_SPEED='9000000',
        )
        == _MIRROR
    )


@pytest.mark.unit
def test_pw_source_keeps_official_when_it_is_faster(tmp_path):
    assert (
        _picked(
            tmp_path,
            FAKE_OFFICIAL_SPEED='9000000',
            FAKE_MIRROR_SPEED='1000000',
        )
        == ''
    )


@pytest.mark.unit
def test_pw_source_never_picks_a_mirror_missing_a_file(tmp_path):
    """A faster mirror that 404s on ANY file must lose to the official CDN."""
    assert (
        _picked(
            tmp_path,
            FAKE_OFFICIAL_SPEED='1000000',
            FAKE_MIRROR_SPEED='9000000',
            FAKE_404='npmmirror.com/binaries/playwright/builds/ffmpeg',
        )
        == ''
    )


@pytest.mark.unit
def test_pw_source_falls_back_to_mirror_when_official_unreachable(tmp_path):
    assert (
        _picked(
            tmp_path,
            FAKE_DOWN='cdn.playwright.dev',
            FAKE_MIRROR_SPEED='500000',
        )
        == _MIRROR
    )


@pytest.mark.unit
def test_pw_source_defaults_to_official_when_nothing_answers(tmp_path):
    # '' lets Playwright use its own CDN fallbacks.
    assert _picked(tmp_path, FAKE_DOWN='https://') == ''


@pytest.mark.unit
def test_pw_install_honors_user_download_host_without_probing(tmp_path):
    result, calls = _run_pw_source(
        tmp_path,
        '_install_playwright_chromium "$PW"',
        PLAYWRIGHT_DOWNLOAD_HOST='https://my-mirror.test',
    )
    assert result.returncode == 0, result.stderr
    assert not [c for c in calls if c.startswith('curl ')], calls
    assert calls == ['https://my-mirror.test|install chromium'], calls


@pytest.mark.unit
def test_pw_install_retries_official_when_mirror_install_fails(tmp_path):
    """The probe may make an install faster, never break a working one."""
    result, calls = _run_pw_source(
        tmp_path,
        '_install_playwright_chromium "$PW"',
        FAKE_OFFICIAL_SPEED='1000000',
        FAKE_MIRROR_SPEED='9000000',
        FAKE_INSTALL_FAILS_FOR=_MIRROR,
    )
    assert result.returncode == 0, result.stderr
    installs = [c for c in calls if '|install chromium' in c]
    assert installs == [
        f'{_MIRROR}|install chromium',
        '|install chromium',
    ], calls


@pytest.mark.unit
def test_every_chromium_install_goes_through_the_source_picker():
    """Both install paths (end-user and --dev) must call the helper; a
    bare `playwright install` would skip the faster-source choice
    silently, and every test above would still pass."""
    text = INSTALL_SH.read_text(encoding='utf-8')
    helper_start = text.index('_install_playwright_chromium() {')
    helper_end = text.index('\n}\n', helper_start)
    outside = text[:helper_start] + text[helper_end:]
    bare = [
        line.strip()
        for line in outside.splitlines()
        if 'playwright"' in line
        and ' install' in line
        and '--dry-run' not in line
        and not line.lstrip().startswith('#')
    ]
    assert not bare, f'bare playwright install outside the helper: {bare}'
    assert outside.count('_install_playwright_chromium "$') == 2, (
        'expected the end-user and --dev paths to call the helper'
    )


# ── Claude Code CLI: installed means it RUNS ─────────────────────────

# A fake npm that lays down what `npm install @anthropic-ai/claude-code`
# does when install scripts are skipped: the package, its install.cjs,
# and a `.bin/claude` stub that answers only once the native binary is
# in place (the marker install.cjs creates).
_FAKE_NPM = """#!/bin/bash
if [ "$1 $2 $3" = "config get registry" ]; then
  echo "${FAKE_NPM_REGISTRY:-}"; exit 0
fi
prefix=""
reg=""
[ -n "$FAKE_NPM_ARGS" ] && echo "$*" > "$FAKE_NPM_ARGS"
[ -n "$FAKE_NPM_LOG" ] && echo "$*" >> "$FAKE_NPM_LOG"
while [ $# -gt 0 ]; do
  [ "$1" = --prefix ] && { prefix=$2; shift; }
  [ "$1" = --registry ] && { reg=$2; shift; }
  shift
done
[ -n "$reg" ] && [ "$reg" = "$FAKE_NPM_FAIL_REGISTRY" ] && exit 1
pkg="$prefix/node_modules/@anthropic-ai/claude-code"
mkdir -p "$pkg" "$prefix/node_modules/.bin"
echo '// install.cjs' > "$pkg/install.cjs"
cat > "$prefix/node_modules/.bin/claude" <<STUB
#!/bin/sh
[ -f "$pkg/native" ] || { echo "claude native binary not installed" >&2; exit 1; }
echo "9.9.9 (Claude Code)"
STUB
chmod +x "$prefix/node_modules/.bin/claude"
exit 0
"""

# `node install.cjs` puts the native binary in place — unless the test
# says the install step itself is broken.
_FAKE_NODE = """#!/bin/bash
[ "$1" = install.cjs ] || exit 2
[ -n "$FAKE_INSTALL_BROKEN" ] && exit 1
touch native
"""


def _run_install_claude(tmp_path, before='', **env):
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir(exist_ok=True)
    for name, body in (('npm', _FAKE_NPM), ('node', _FAKE_NODE)):
        p = fake_bin / name
        p.write_text(body, encoding='utf-8')
        p.chmod(0o755)
    home = tmp_path / 'vs-home'
    return subprocess.run(
        [
            shutil.which('bash'),
            '-c',
            # install.sh runs under `set -e`; read the status in an `if`.
            f'source "{INSTALL_SH}"; OS=macos; {before}'
            'if install_claude; then echo RC=0; else echo "RC=$?"; fi',
        ],
        env={
            'PATH': f'{fake_bin}:/usr/bin:/bin',
            'HOME': str(tmp_path),
            'VIBE_HOME': str(home),
            'VIBE_SELLER_INSTALL_SH_NO_MAIN': '1',
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )


@pytest.mark.unit
def test_install_claude_runs_the_install_step_npm_skipped(tmp_path):
    """Newer npm skips the package's postinstall and still exits 0. The
    installer must run that step itself and report the CLI's version."""
    result = _run_install_claude(tmp_path)
    out = result.stdout + result.stderr
    assert 'RC=0' in out, out
    assert 'running it (node install.cjs)' in out, out
    assert '9.9.9 (Claude Code)' in out, out


def _checkout_naming(tmp_path, claude_version):
    """A --dev checkout whose app/bundle_pins.json names a claude."""
    root = tmp_path / 'checkout'
    (root / 'app').mkdir(parents=True)
    pins = json.loads(
        (REPO_ROOT / 'app/bundle_pins.json').read_text(encoding='utf-8')
    )
    pins['claude_code']['version'] = claude_version
    (root / 'app/bundle_pins.json').write_text(
        json.dumps(pins, indent=2), encoding='utf-8'
    )
    return root


@pytest.mark.unit
@pytest.mark.parametrize(
    'dev,pinned,want',
    [
        # CI stamped the release's pair: the e2e runs that CLI.
        ('true', '2.1.336', '2.1.336'),
        # The repo's own value, and the end-user path: the newest.
        ('true', 'latest', 'latest'),
        ('false', '2.1.336', 'latest'),
    ],
)
def test_install_claude_installs_the_checkouts_bundled_version(
    tmp_path, dev, pinned, want
):
    root = _checkout_naming(tmp_path, pinned)
    args = tmp_path / 'npm-args'
    result = _run_install_claude(
        tmp_path,
        before=f'DEV={dev}; SCRIPT_DIR="{root}"; ',
        FAKE_NPM_ARGS=str(args),
    )
    out = result.stdout + result.stderr
    assert 'RC=0' in out, out
    npm_args = args.read_text(encoding='utf-8').split()
    assert f'@anthropic-ai/claude-code@{want}' in npm_args


@pytest.mark.unit
@pytest.mark.parametrize(
    'answer,want',
    [('2.1.336', '2.1.336'), ('', 'latest'), ('2; rm -rf /', 'latest')],
)
def test_an_end_user_install_gets_the_releases_claude(tmp_path, answer, want):
    """The end-user path installs the CLI the installed release names
    (its bundle manifest), the one its build was tested with."""
    tool_py = tmp_path / 'tool-python'
    tool_py.write_text(f'#!/bin/sh\necho "{answer}"\n', encoding='utf-8')
    tool_py.chmod(0o755)
    args = tmp_path / 'npm-args'
    result = _run_install_claude(
        tmp_path,
        before=f'DEV=false; _TOOL_PY="{tool_py}"; ',
        FAKE_NPM_ARGS=str(args),
    )
    out = result.stdout + result.stderr
    assert 'RC=0' in out, out
    npm_args = args.read_text(encoding='utf-8').split()
    assert f'@anthropic-ai/claude-code@{want}' in npm_args


def _app_naming(root, claude_version):
    """An `app` package whose bundle names `claude_version`."""
    (root / 'app').mkdir(parents=True)
    (root / 'app/__init__.py').write_text('', encoding='utf-8')
    (root / 'app/bundle.py').write_text(
        f'def pinned_claude_version():\n    return {claude_version!r}\n',
        encoding='utf-8',
    )


@pytest.mark.unit
def test_the_installed_manifest_wins_over_a_checkout_in_the_cwd(tmp_path):
    """CI runs install.sh inside a checkout whose own app/ says
    "latest"; the CLI must still be the one the installed wheel names."""
    venv = tmp_path / 'tool-venv'
    subprocess.run(
        [shutil.which('python3'), '-m', 'venv', '--without-pip', str(venv)],
        check=True,
    )
    _app_naming(next(venv.glob('lib/python*/site-packages')), '2.1.336')
    checkout = tmp_path / 'checkout'
    _app_naming(checkout, 'latest')
    args = tmp_path / 'npm-args'
    result = _run_install_claude(
        tmp_path,
        before=f'cd "{checkout}"; DEV=false; _TOOL_PY="{venv}/bin/python"; ',
        FAKE_NPM_ARGS=str(args),
    )
    out = result.stdout + result.stderr
    assert 'RC=0' in out, out
    npm_args = args.read_text(encoding='utf-8').split()
    assert '@anthropic-ai/claude-code@2.1.336' in npm_args


# Every network and system step of _install_via_pip stubbed: the test
# watches which install steps run, by index.
_PIP_STUBS = """
OS=macos
for f in check_curl check_uv check_lsof check_sqlite3 check_node \\
         fix_npm_permissions; do eval "$f() { :; }"; done
curl() {
    case "$*" in
        *json*) echo '{"urls":[{"packagetype":"bdist_wheel",
            "url":"https://x/vibe_seller-0.0.1.dev1-py3-none-any.whl"}]}';;
    esac
}
uv() {
    if [ "$1 $2" = 'tool dir' ]; then echo "$TOOLS"; else echo "UV $*"; fi
}
_install_playwright_chromium() { echo "CHROMIUM $1"; }
_install_bundled_claude() { echo CLAUDE; }
"""


@pytest.mark.unit
@pytest.mark.parametrize(
    'flags', ['TEST_PYPI=true VERSION=0.0.1.dev1', 'TEST_PYPI=false']
)
def test_every_index_installs_chromium_and_the_cli(tmp_path, flags):
    """The release gate's TestPyPI install sets up what a user's PyPI
    install does; without Chromium its first browser task is refused
    while the server is still downloading the engine."""
    tools = tmp_path / 'tools'
    pw = tools / 'vibe-seller/bin/playwright'
    pw.parent.mkdir(parents=True)
    pw.write_text('#!/bin/sh\n', encoding='utf-8')
    pw.chmod(0o755)
    result = _run_sourced(
        tmp_path,
        f'{_PIP_STUBS}\n{flags}; _install_via_pip',
        env={'TOOLS': str(tools)},
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert 'UV tool install' in out, out
    assert f'CHROMIUM {pw}' in out, out
    assert 'CLAUDE' in out, out


@pytest.mark.unit
def test_root_install_deps_writes_no_bytecode_into_the_venv(tmp_path):
    """`install-deps` runs as root: Python writing __pycache__ then
    would leave root-owned files the user's upgrade cannot replace."""
    log = tmp_path / 'pw.log'
    pw = (
        '#!/bin/bash\n'
        'echo "$*|${PYTHONDONTWRITEBYTECODE:-}" >> "$PW_LOG"\n'
        '[[ "$*" == *--dry-run* ]] || exit 0\n'
    )
    result = _run_sourced(
        tmp_path,
        'OS=linux; _apt() { return 1; }; is_root() { return 0; }; '
        'PLAYWRIGHT_DOWNLOAD_HOST=x; _install_playwright_chromium playwright',
        fakes=[('playwright', pw)],
        env={'PW_LOG': str(log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = log.read_text(encoding='utf-8').splitlines()
    assert 'install-deps chromium|1' in calls, calls


@pytest.mark.unit
@pytest.mark.parametrize('foreign,reclaimed', [('', False), ('x', True)])
def test_a_venv_with_root_owned_files_is_handed_back(
    tmp_path, foreign, reclaimed
):
    """An install a previous install.sh left with root-owned files gets
    them back, so `uv tool install` can replace the venv."""
    tools = tmp_path / 'tools'
    (tools / 'vibe-seller').mkdir(parents=True)
    result = _run_sourced(
        tmp_path,
        'is_root() { return 1; }; _reclaim_tool_dir',
        fakes=[
            ('uv', f'#!/bin/sh\necho "{tools}"\n'),
            ('find', f'#!/bin/sh\n[ -n "{foreign}" ] && echo "$1/x"\nexit 0\n'),
            ('sudo', '#!/bin/sh\necho "SUDO $*"\n'),
        ],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert ('SUDO env chown -R' in result.stdout) is reclaimed, result.stdout


@pytest.mark.unit
def test_install_claude_never_reports_a_cli_that_does_not_run(tmp_path):
    result = _run_install_claude(tmp_path, FAKE_INSTALL_BROKEN='1')
    out = result.stdout + result.stderr
    assert 'RC=1' in out, out
    assert 'installed but does not run' in out, out
    assert 'claude CLI installed (project-local)' not in out, out


# ── Shared harness for the functions below ───────────────────────────


def _run_sourced(tmp_path, call, fakes=(), env=None, os_type=None):
    """Source install.sh without main(), then run `call` in bash.

    `fakes` is (name, script body) pairs put first on PATH. Returns the
    completed process; stdout+stderr are in .stdout/.stderr.
    """
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir(exist_ok=True)
    for name, body in fakes:
        p = fake_bin / name
        p.write_text(body, encoding='utf-8')
        p.chmod(0o755)
    home = tmp_path / 'home'
    home.mkdir(exist_ok=True)
    prefix = f'OSTYPE={os_type}; ' if os_type else ''
    return subprocess.run(
        [shutil.which('bash'), '-c', f'{prefix}source "{INSTALL_SH}"; {call}'],
        env={
            'PATH': f'{fake_bin}:/usr/bin:/bin',
            'HOME': str(home),
            'VIBE_SELLER_INSTALL_SH_NO_MAIN': '1',
            **(env or {}),
        },
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )


# ── System proxy: used when it answers, ignored when it doesn't ──────
#
# Browsers follow the macOS "system proxy"; curl/uv/npm/git/Playwright
# read only *_proxy env vars. A user whose proxy client is on reached
# GitHub in the browser while install.sh stalled on its first download.

_SCUTIL_HTTP_AND_SOCKS = """#!/bin/sh
cat <<EOF
<dictionary> {
  HTTPEnable : 1
  HTTPPort : 7890
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 7890
  HTTPSProxy : 127.0.0.1
  SOCKSEnable : 1
  SOCKSPort : 7891
  SOCKSProxy : 127.0.0.1
}
EOF
"""

_SCUTIL_SOCKS_ONLY = """#!/bin/sh
cat <<EOF
<dictionary> {
  HTTPEnable : 0
  SOCKSEnable : 1
  SOCKSPort : 1080
  SOCKSProxy : 10.0.0.2
}
EOF
"""

_SCUTIL_NONE = """#!/bin/sh
cat <<EOF
<dictionary> {
  HTTPEnable : 0
  HTTPSEnable : 0
  SOCKSEnable : 0
}
EOF
"""

# Answers through a proxy only when FAKE_PROXY_ALIVE=1; logs each call.
_FAKE_PROXY_CURL = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
if [ "$FAKE_PROXY_ALIVE" = 1 ]; then printf 200; exit 0; fi
printf 000; exit 7
"""

_PRINT_PROXY_ENV = (
    'echo "https_proxy=${https_proxy:-} HTTPS_PROXY=${HTTPS_PROXY:-} '
    'http_proxy=${http_proxy:-} all_proxy=${all_proxy:-} '
    'no_proxy=${no_proxy:-}"'
)


def _proxy_run(tmp_path, scutil, alive, **env):
    log = tmp_path / 'calls.log'
    log.write_text('', encoding='utf-8')
    result = _run_sourced(
        tmp_path,
        f'setup_proxy; {_PRINT_PROXY_ENV}',
        fakes=(('scutil', scutil), ('curl', _FAKE_PROXY_CURL)),
        env={
            'FAKE_LOG': str(log),
            'FAKE_PROXY_ALIVE': '1' if alive else '0',
            **env,
        },
    )
    assert result.returncode == 0, result.stderr
    return result, log.read_text(encoding='utf-8')


@pytest.mark.unit
def test_system_proxy_prefers_http_over_socks(tmp_path):
    result = _run_sourced(
        tmp_path,
        'echo "P=[$(_system_proxy)]"',
        fakes=(('scutil', _SCUTIL_HTTP_AND_SOCKS),),
    )
    assert 'P=[http://127.0.0.1:7890]' in result.stdout, result


@pytest.mark.unit
def test_system_proxy_socks_only(tmp_path):
    result = _run_sourced(
        tmp_path,
        'echo "P=[$(_system_proxy)]"',
        fakes=(('scutil', _SCUTIL_SOCKS_ONLY),),
    )
    assert 'P=[socks5h://10.0.0.2:1080]' in result.stdout, result


@pytest.mark.unit
def test_system_proxy_none_when_disabled(tmp_path):
    result = _run_sourced(
        tmp_path,
        'echo "P=[$(_system_proxy)]"',
        fakes=(('scutil', _SCUTIL_NONE),),
    )
    assert 'P=[]' in result.stdout, result


@pytest.mark.unit
def test_live_system_proxy_is_exported_for_every_downloader(tmp_path):
    result, calls = _proxy_run(tmp_path, _SCUTIL_HTTP_AND_SOCKS, alive=True)
    p = 'http://127.0.0.1:7890'
    assert f'https_proxy={p} HTTPS_PROXY={p}' in result.stdout, result
    assert f'http_proxy={p} all_proxy={p}' in result.stdout, result
    # Local servers (vibe-seller's own health checks) never go through it.
    assert 'no_proxy=localhost,127.0.0.1,::1' in result.stdout, result
    assert 'Using your system proxy' in result.stdout, result
    # It was probed through the proxy before being trusted.
    assert f'-x {p}' in calls, calls


@pytest.mark.unit
def test_dead_system_proxy_falls_back_to_direct_network(tmp_path):
    result, _ = _proxy_run(tmp_path, _SCUTIL_HTTP_AND_SOCKS, alive=False)
    assert 'https_proxy= HTTPS_PROXY= http_proxy= all_proxy=' in (
        result.stdout
    ), result
    assert 'not answering' in result.stderr, result


@pytest.mark.unit
def test_no_system_proxy_changes_nothing(tmp_path):
    result, calls = _proxy_run(tmp_path, _SCUTIL_NONE, alive=True)
    assert 'https_proxy= HTTPS_PROXY=' in result.stdout, result
    assert calls == '', 'no proxy configured, nothing to probe'


@pytest.mark.unit
def test_user_set_proxy_env_wins_unprobed(tmp_path):
    result, calls = _proxy_run(
        tmp_path,
        _SCUTIL_HTTP_AND_SOCKS,
        alive=True,
        https_proxy='http://corp-proxy:3128',
    )
    assert 'https_proxy=http://corp-proxy:3128' in result.stdout, result
    assert calls == '', calls


@pytest.mark.unit
def test_proxy_detection_can_be_switched_off(tmp_path):
    result, calls = _proxy_run(
        tmp_path, _SCUTIL_HTTP_AND_SOCKS, alive=True, VIBE_SELLER_PROXY='off'
    )
    assert 'https_proxy= HTTPS_PROXY=' in result.stdout, result
    assert calls == '', calls


# Emulates the -w contract _proxy_alive reads: "<code> <size> <speed>".
# A proxy that answers but moved a substantial read at a crawl.
_FAKE_PROXY_CURL_SLOW = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
if [ "$FAKE_PROXY_ALIVE" = 1 ]; then printf '200 131072 7000'; exit 0; fi
printf '000 0 0'; exit 7
"""

# A small page that answers at once — its speed says nothing about
# throughput, so it must not be judged by the floor.
_FAKE_PROXY_CURL_SMALL = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
if [ "$FAKE_PROXY_ALIVE" = 1 ]; then printf '200 2048 999999'; exit 0; fi
printf '000 0 0'; exit 7
"""


def _proxy_run_with_curl(tmp_path, scutil, curl_body, alive=True):
    log = tmp_path / 'calls.log'
    log.write_text('', encoding='utf-8')
    result = _run_sourced(
        tmp_path,
        f'setup_proxy; {_PRINT_PROXY_ENV}',
        fakes=(('scutil', scutil), ('curl', curl_body)),
        env={
            'FAKE_LOG': str(log),
            'FAKE_PROXY_ALIVE': '1' if alive else '0',
        },
    )
    assert result.returncode == 0, result.stderr
    return result


@pytest.mark.unit
def test_a_slow_proxy_is_rejected_like_a_dead_one(tmp_path):
    """A proxy that answers but moves 7 KB/s is not a usable path for
    an install that downloads hundreds of MB — the probe reads a
    bounded block and rejects it as not answering, and the install
    goes over the direct network."""
    result = _proxy_run_with_curl(
        tmp_path, _SCUTIL_HTTP_AND_SOCKS, _FAKE_PROXY_CURL_SLOW
    )
    assert 'https_proxy= HTTPS_PROXY=' in result.stdout, result
    assert 'not answering' in result.stderr, result


@pytest.mark.unit
def test_a_small_fast_answer_still_counts_as_alive(tmp_path):
    """A proxy whose probe page is small (an error page, a redirect)
    answered at once is a working proxy — the speed floor only
    judges substantial reads."""
    result = _proxy_run_with_curl(
        tmp_path, _SCUTIL_HTTP_AND_SOCKS, _FAKE_PROXY_CURL_SMALL
    )
    assert 'https_proxy=http://127.0.0.1:7890' in result.stdout, result
    assert 'Using your system proxy' in result.stdout, result


@pytest.mark.unit
def test_print_path_never_probes_a_proxy(tmp_path):
    """--print-path is captured by start.sh; a probe would slow every
    start and its chatter would corrupt the captured PATH."""
    log = tmp_path / 'calls.log'
    log.write_text('', encoding='utf-8')
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir()
    for name, body in (
        ('scutil', _SCUTIL_HTTP_AND_SOCKS),
        ('curl', _FAKE_PROXY_CURL),
    ):
        (fake_bin / name).write_text(body, encoding='utf-8')
        (fake_bin / name).chmod(0o755)
    home = tmp_path / 'home'
    home.mkdir()
    result = subprocess.run(
        [shutil.which('bash'), str(INSTALL_SH), '--print-path'],
        env={
            'PATH': f'{fake_bin}:/usr/bin:/bin',
            'HOME': str(home),
            'FAKE_LOG': str(log),
            'FAKE_PROXY_ALIVE': '1',
        },
        capture_output=True,
        text=True,
        timeout=60,
        encoding='utf-8',
    )
    assert result.returncode == 0, result.stderr
    assert log.read_text(encoding='utf-8') == ''
    assert 'proxy' not in result.stdout + result.stderr


# ── Oldest supported macOS: refuse before downloading anything ───────


def _sw_vers(version):
    return f'#!/bin/sh\necho {version}\n'


def _os_check(tmp_path, version, os_type='darwin20.0'):
    return _run_sourced(
        tmp_path,
        'check_os_version; echo PASSED',
        fakes=(('sw_vers', _sw_vers(version)),),
        os_type=os_type,
    )


@pytest.mark.unit
@pytest.mark.parametrize('version', ['11.1', '12.7.6'])
def test_macos_older_than_13_is_refused(tmp_path, version):
    result = _os_check(tmp_path, version)
    assert result.returncode == 1, result
    assert 'PASSED' not in result.stdout
    assert f'macOS {version} is not supported' in result.stderr
    assert 'Software Update' in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize('version', ['13.0', '14.6.1', '15.2', '26.1'])
def test_macos_13_and_newer_pass(tmp_path, version):
    result = _os_check(tmp_path, version)
    assert result.returncode == 0, result.stderr
    assert 'PASSED' in result.stdout


@pytest.mark.unit
def test_os_check_ignores_linux(tmp_path):
    result = _os_check(tmp_path, '11.1', os_type='linux-gnu')
    assert result.returncode == 0, result.stderr
    assert 'PASSED' in result.stdout


@pytest.mark.unit
def test_os_check_runs_before_any_download():
    """The check must sit ahead of the proxy probe, the --dev clone and
    every installer — the point is to stop before ~400 MB of downloads.
    """
    text = INSTALL_SH.read_text(encoding='utf-8')
    call = text.index('\n    check_os_version\n')
    for later in (
        '\n    setup_proxy\n',
        'git clone "$REPO_URL"',
        '\nmain() {',
    ):
        assert call < text.index(later), later


# ── macOS without Homebrew: Node from the official tarball ───────────

# Serves SHASUMS256.txt and the tarball; FAKE_DOWN_HOST never answers.
_FAKE_NODE_CURL = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
out=""
url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out=$2; shift ;;
    http*) url=$1 ;;
  esac
  shift
done
if [ -n "$FAKE_DOWN_HOST" ] && [[ "$url" == *"$FAKE_DOWN_HOST"* ]]; then
  exit 7
fi
case "$url" in
  */SHASUMS256.txt)
    echo "abc  node-v22.9.9-darwin-x64.tar.gz"
    echo "def  node-v22.9.9-darwin-arm64.tar.gz" ;;
  *.tar.gz) cp "$FAKE_TARBALL" "$out" ;;
  *) exit 22 ;;
esac
"""


def _node_tarball(tmp_path):
    root = tmp_path / 'tarsrc' / 'node-v22.9.9-darwin-x64' / 'bin'
    root.mkdir(parents=True)
    (root / 'node').write_text('#!/bin/sh\necho v22.9.9\n', encoding='utf-8')
    (root / 'node').chmod(0o755)
    (root / 'npm').write_text('#!/bin/sh\necho 10.0.0\n', encoding='utf-8')
    (root / 'npm').chmod(0o755)
    tarball = tmp_path / 'node.tar.gz'
    subprocess.run(
        ['tar', '-czf', str(tarball), '-C', str(tmp_path / 'tarsrc'), '.'],
        check=True,
    )
    return tarball


def _install_node_no_brew(tmp_path, **env):
    log = tmp_path / 'calls.log'
    log.write_text('', encoding='utf-8')
    result = _run_sourced(
        tmp_path,
        'OS=macos; ARCH=x86_64; install_node; echo "NODE=$(node -v)"',
        fakes=(('curl', _FAKE_NODE_CURL),),
        env={
            'FAKE_LOG': str(log),
            'FAKE_TARBALL': str(_node_tarball(tmp_path)),
            **env,
        },
    )
    return result, log.read_text(encoding='utf-8')


@pytest.mark.unit
def test_macos_without_homebrew_installs_node_tarball(tmp_path):
    result, calls = _install_node_no_brew(tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'NODE=v22.9.9' in result.stdout, result
    home = tmp_path / 'home'
    assert (home / '.local' / 'bin' / 'node').resolve() == (
        home / '.local/node/node-v22.9.9-darwin-x64/bin/node'
    ).resolve()
    assert 'nodejs.org/dist/latest-v22.x' in calls, calls
    assert 'Homebrew' not in result.stderr


@pytest.mark.unit
def test_node_tarball_falls_back_to_mirror(tmp_path):
    result, calls = _install_node_no_brew(tmp_path, FAKE_DOWN_HOST='nodejs.org')
    assert result.returncode == 0, result.stderr
    assert 'NODE=v22.9.9' in result.stdout, result
    assert 'npmmirror.com/mirrors/node/latest-v22.x/node-v22.9.9' in calls


# ── A claude that is present but does not run is not "found" ─────────


@pytest.mark.unit
def test_check_claude_rejects_a_cli_that_does_not_run(tmp_path):
    """Re-running install.sh after Claude Code failed to start (macOS 11:
    dyld abort) printed "[ok] claude CLI found" and hid the failure."""
    vs_home = tmp_path / 'vs'
    bin_dir = vs_home / 'node_modules' / '.bin'
    bin_dir.mkdir(parents=True)
    claude = bin_dir / 'claude'
    claude.write_text(
        '#!/bin/sh\necho "dyld: Symbol not found" >&2\nexit 134\n',
        encoding='utf-8',
    )
    claude.chmod(0o755)
    result = _run_sourced(
        tmp_path,
        'if check_claude; then echo FOUND; else echo MISSING; fi',
        env={'VIBE_HOME': str(vs_home)},
    )
    assert 'MISSING' in result.stdout, result
    assert 'claude CLI found' not in result.stdout


@pytest.mark.unit
def test_check_claude_accepts_a_cli_that_runs(tmp_path):
    vs_home = tmp_path / 'vs'
    bin_dir = vs_home / 'node_modules' / '.bin'
    bin_dir.mkdir(parents=True)
    claude = bin_dir / 'claude'
    claude.write_text(
        '#!/bin/sh\necho "2.1.0 (Claude Code)"\n', encoding='utf-8'
    )
    claude.chmod(0o755)
    result = _run_sourced(
        tmp_path,
        'if check_claude; then echo FOUND; else echo MISSING; fi',
        env={'VIBE_HOME': str(vs_home)},
    )
    assert 'FOUND' in result.stdout, result


# ── Root commands keep the proxy ─────────────────────────────────────

# sudo resets the environment; this one shows what reached the command.
_FAKE_SUDO = '#!/bin/sh\necho "SUDO $*"\n'


@pytest.mark.unit
def test_sudo_carries_the_proxy_to_root_commands(tmp_path):
    """sudo's env_reset dropped *_proxy, so behind a proxy apt went
    direct and failed (seen in the blocked-network install test)."""
    result = _run_sourced(
        tmp_path,
        'is_root() { return 1; }; _sudo apt-get update -qq',
        fakes=(('sudo', _FAKE_SUDO),),
        env={'https_proxy': 'http://p:7890', 'no_proxy': 'localhost'},
    )
    assert result.returncode == 0, result.stderr
    assert (
        'SUDO env https_proxy=http://p:7890 no_proxy=localhost '
        'apt-get update -qq'
    ) in result.stdout, result


@pytest.mark.unit
def test_sudo_without_a_proxy_is_plain_sudo(tmp_path):
    result = _run_sourced(
        tmp_path,
        'is_root() { return 1; }; _sudo apt-get update -qq',
        fakes=(('sudo', _FAKE_SUDO),),
    )
    assert 'SUDO env apt-get update -qq' in result.stdout, result


@pytest.mark.unit
def test_no_bare_sudo_package_installs():
    """Every root command goes through _sudo, or it loses the proxy."""
    code = [
        line.strip()
        for line in INSTALL_SH.read_text(encoding='utf-8').splitlines()
        if not line.lstrip().startswith('#')
    ]
    # Allowed: the credential check (sudo -n / -v) and _sudo itself.
    bare = [
        line
        for line in code
        if line.startswith('sudo ')
        and not line.startswith(('sudo -n', 'sudo -v', 'sudo env '))
    ]
    assert not bare, bare
    # Playwright's --with-deps calls sudo itself and loses the proxy.
    assert not [line for line in code if '--with-deps' in line]


# ── Claude Code CLI: which npm registry ──────────────────────────────

# `curl -w '%{time_total}'` as the registry probe sees it: npmmirror
# answers in FAKE_T_CN seconds, the public registry in FAKE_T_PUB.
_FAKE_REGISTRY_CURL = """#!/bin/bash
for a in "$@"; do url=$a; done
case "$url" in
  *npmmirror*) printf '%s' "${FAKE_T_CN:-1}" ;;
  *) printf '%s' "${FAKE_T_PUB:-1}" ;;
esac
"""


def _run_with_registry(tmp_path, **env):
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir(exist_ok=True)
    (fake_bin / 'curl').write_text(_FAKE_REGISTRY_CURL, encoding='utf-8')
    (fake_bin / 'curl').chmod(0o755)
    log = tmp_path / 'npm.log'
    result = _run_install_claude(tmp_path, FAKE_NPM_LOG=str(log), **env)
    calls = log.read_text(encoding='utf-8').splitlines() if log.exists() else []
    return result, calls


@pytest.mark.unit
def test_a_registry_the_user_chose_is_the_only_one(tmp_path):
    result, calls = _run_with_registry(
        tmp_path, FAKE_NPM_REGISTRY='https://npm.example.com/'
    )
    assert 'RC=0' in result.stdout, result.stderr
    assert len(calls) == 1 and '--registry' not in calls[0]


@pytest.mark.unit
def test_the_quicker_registry_is_installed_from(tmp_path):
    result, calls = _run_with_registry(
        tmp_path,
        FAKE_NPM_REGISTRY='https://registry.npmjs.org/',
        FAKE_T_CN='0.2',
        FAKE_T_PUB='3.5',
    )
    assert 'RC=0' in result.stdout, result.stderr
    assert len(calls) == 1
    assert '--registry https://registry.npmmirror.com/' in calls[0]


@pytest.mark.unit
def test_a_failed_registry_hands_over_to_the_other(tmp_path):
    result, calls = _run_with_registry(
        tmp_path,
        FAKE_NPM_REGISTRY='https://registry.npmjs.org/',
        FAKE_T_CN='3.5',
        FAKE_T_PUB='0.2',
        FAKE_NPM_FAIL_REGISTRY='https://registry.npmjs.org/',
    )
    assert 'RC=0' in result.stdout, result.stderr
    assert [c.split('--registry ')[1].split()[0] for c in calls] == [
        'https://registry.npmjs.org/',
        'https://registry.npmmirror.com/',
    ]


# ── Package sources: quickest index wins, exports for the rest ──────
#
# setup_package_sources times pypi.org against the mainland mirrors
# (VIBE_PYPI_INDEXES points the bash at local fake indexes instead of
# the real ones) and exports UV_DEFAULT_INDEX + PIP_INDEX_URL for the
# rest of the script; npmmirror's python-build-standalone copy gets
# UV_PYTHON_INSTALL_MIRROR when it answers quicker than GitHub. Same
# rules as app/download_sources.py.


def _run_sources(tmp_path, call, fakes=(), **env):
    """Source install.sh (no main) and run `call`, real curl on PATH."""
    return _run_sourced(tmp_path, call, fakes=fakes, env=env)


def _print_sources_env():
    return (
        'echo "IDX=[${UV_DEFAULT_INDEX:-}] PIP=[${PIP_INDEX_URL:-}] '
        'PY=[${UV_PYTHON_INSTALL_MIRROR:-}]"'
    )


@pytest.mark.unit
def test_the_quickest_index_is_exported(tmp_path):
    """A slow mirror and a quick one: the quick one feeds uv and pip."""
    slow = FakeIndex(mode='slow', rate=400 * 1024).start()
    fast = FakeIndex(mode='ok').start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_print_sources_env()}',
            VIBE_PYPI_INDEXES=f'{slow.url},{fast.url}',
            VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
        )
    finally:
        slow.stop()
        fast.stop()
    assert result.returncode == 0, result.stderr
    assert f'IDX=[{fast.url}] PIP=[{fast.url}] PY=[]' in result.stdout, (
        result.stdout + result.stderr
    )


@pytest.mark.unit
def test_the_official_index_exports_nothing(tmp_path):
    """The first candidate counts as the official one: when it is also
    the quickest, uv and pip keep their own default."""
    official = FakeIndex(mode='ok').start()
    slow = FakeIndex(mode='slow', rate=400 * 1024).start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_print_sources_env()}',
            VIBE_PYPI_INDEXES=f'{official.url},{slow.url}',
            VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
        )
    finally:
        official.stop()
        slow.stop()
    assert result.returncode == 0, result.stderr
    assert 'IDX=[] PIP=[]' in result.stdout, result.stdout + result.stderr


@pytest.mark.unit
def test_a_users_own_index_is_used_alone(tmp_path):
    """An exported index var wins unprobed: no request reaches the
    candidates at all."""
    idx = FakeIndex(mode='ok').start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_print_sources_env()}',
            VIBE_PYPI_INDEXES=idx.url,
            PIP_INDEX_URL='https://corp.example/simple/',
        )
        assert result.returncode == 0, result.stderr
        # Nothing was added — the user's own index stays as it was.
        assert 'IDX=[] PIP=[https://corp.example/simple/]' in (result.stdout), (
            result.stdout + result.stderr
        )
        assert idx.requests == [], idx.requests
    finally:
        idx.stop()


@pytest.mark.unit
def test_mirror_off_leaves_the_env_alone(tmp_path):
    idx = FakeIndex(mode='ok').start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_print_sources_env()}',
            VIBE_PYPI_INDEXES=idx.url,
            VIBE_SELLER_MIRROR='off',
        )
        assert result.returncode == 0, result.stderr
        assert 'IDX=[] PIP=[] PY=[]' in result.stdout, (
            result.stdout + result.stderr
        )
        assert idx.requests == [], idx.requests
    finally:
        idx.stop()


@pytest.mark.unit
def test_no_index_answering_exports_nothing(tmp_path):
    """Every candidate down: no export, and the script carries on —
    the installs still try the tools' own default."""
    result = _run_sources(
        tmp_path,
        f'setup_package_sources; {_print_sources_env()}',
        VIBE_PYPI_INDEXES=f'{dead_url()},{dead_url()}',
        VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
    )
    assert result.returncode == 0, result.stderr
    assert 'IDX=[] PIP=[] PY=[]' in result.stdout, result.stdout + result.stderr


_PRINT_SOURCES_PROXY_ENV = (
    'echo "IDX=[${UV_DEFAULT_INDEX:-}] NP=[${no_proxy:-}] '
    'NPU=[${NO_PROXY:-}] PP=[${https_proxy:-}]"'
)


@pytest.mark.unit
def test_the_race_tries_direct_when_the_proxy_path_is_dead(tmp_path):
    """The reported China case: a proxy is in effect (fine for its
    other routes) but its route to every package index is dead. The
    race must probe the indexes DIRECT as well — not only through the
    exported proxy — pick the mirror it finds there, and hand uv both
    halves of the decision: the index, and a no_proxy that routes the
    installers around the proxy for it."""
    mirror = FakeIndex(mode='ok').start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_PRINT_SOURCES_PROXY_ENV}',
            VIBE_PYPI_INDEXES=f'{dead_url()},{mirror.url}',
            VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
            https_proxy='http://127.0.0.1:9',
        )
    finally:
        mirror.stop()
    assert result.returncode == 0, result.stderr
    assert f'IDX=[{mirror.url}]' in result.stdout, result.stdout
    host = mirror.url.split('//', 1)[1].split('/', 1)[0]
    assert f'NP=[{host}]' in result.stdout, result.stdout
    assert f'NPU=[{host}]' in result.stdout, result.stdout
    # The proxy itself stays exported — everything else keeps it.
    assert 'PP=[http://127.0.0.1:9]' in result.stdout, result.stdout


@pytest.mark.unit
def test_the_official_index_won_direct_and_bypasses_the_proxy(tmp_path):
    """When the official index itself is quickest over the direct
    network, no index var is exported (the tools' default) — but the
    direct path must still be handed to uv and pip via no_proxy,
    naming the official index's own host and its file host."""
    official = FakeIndex(mode='ok').start()
    slow = FakeIndex(mode='slow', rate=400 * 1024).start()
    try:
        result = _run_sources(
            tmp_path,
            f'setup_package_sources; {_PRINT_SOURCES_PROXY_ENV}',
            VIBE_PYPI_INDEXES=f'{official.url},{slow.url}',
            VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
            https_proxy='http://127.0.0.1:9',
        )
    finally:
        official.stop()
        slow.stop()
    assert result.returncode == 0, result.stderr
    assert 'IDX=[]' in result.stdout, result.stdout
    host = official.url.split('//', 1)[1].split('/', 1)[0]
    assert f'NP=[{host}]' in result.stdout, result.stdout


@pytest.mark.unit
def test_no_index_answering_says_so(tmp_path):
    """Every candidate dead on every path: the tools' own default is
    tried, and the user is told — not left wondering why nothing was
    chosen."""
    result = _run_sources(
        tmp_path,
        f'setup_package_sources; {_print_sources_env()}',
        VIBE_PYPI_INDEXES=f'{dead_url()},{dead_url()}',
        VIBE_PYTHON_BUILD_MIRRORS='http://127.0.0.1:9/a,http://127.0.0.1:9/b',
        https_proxy='http://127.0.0.1:9',
    )
    assert result.returncode == 0, result.stderr
    assert 'IDX=[] PIP=[] PY=[]' in result.stdout, result.stdout
    assert 'No package index answered' in result.stderr, result.stderr


# `curl -w '%{time_total}'` for the python-builds probe: the mirror
# answers in FAKE_T_CN seconds, GitHub in FAKE_T_GH. Any other URL
# (the PyPI candidates) also "answers", with no wheel links in the
# body, so those probes simply fail and export nothing.
_FAKE_SOURCES_CURL = """#!/bin/bash
url=""
for a in "$@"; do
  case "$a" in http*) url=$a ;; esac
done
case "$url" in
  *cn.test*) printf '%s' "${FAKE_T_CN:-1}" ;;
  *) printf '%s' "${FAKE_T_GH:-1}" ;;
esac
"""


@pytest.mark.unit
def test_the_python_mirror_when_it_answers_quicker(tmp_path):
    result = _run_sources(
        tmp_path,
        f'setup_package_sources; {_print_sources_env()}',
        fakes=(('curl', _FAKE_SOURCES_CURL),),
        VIBE_PYTHON_BUILD_MIRRORS='https://gh.test/builds,https://cn.test/builds',
        FAKE_T_CN='0.2',
        FAKE_T_GH='5.0',
    )
    assert result.returncode == 0, result.stderr
    assert 'IDX=[] PIP=[] PY=[https://cn.test/builds]' in result.stdout, (
        result.stdout + result.stderr
    )


@pytest.mark.unit
def test_no_python_mirror_when_github_is_quicker(tmp_path):
    result = _run_sources(
        tmp_path,
        f'setup_package_sources; {_print_sources_env()}',
        fakes=(('curl', _FAKE_SOURCES_CURL),),
        VIBE_PYTHON_BUILD_MIRRORS='https://gh.test/builds,https://cn.test/builds',
        FAKE_T_CN='5.0',
        FAKE_T_GH='0.2',
    )
    assert result.returncode == 0, result.stderr
    assert 'PY=[]' in result.stdout, result.stdout + result.stderr


# ── uv from a mirror's wheel ─────────────────────────────────────────
#
# When a mirror won the index race, install_uv takes uv's wheel from it
# (the binary ships inside uv-<ver>-py3-none-<plat>.whl) instead of the
# astral.sh installer, which fetches from GitHub — the host the mirror
# just beat.


def _uv_platform_tag() -> str:
    """The wheel tag pattern bash will pick here, asked from bash
    itself (so the test and the installer cannot disagree)."""
    out = subprocess.run(
        [
            shutil.which('bash'),
            '-c',
            f'source "{INSTALL_SH}"; echo "$(_uv_wheel_plat)"',
        ],
        env={
            'PATH': '/usr/bin:/bin',
            'HOME': '/tmp',
            'VIBE_SELLER_INSTALL_SH_NO_MAIN': '1',
        },
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.unit
def test_install_uv_from_the_mirror_wheel(tmp_path):
    plat = _uv_platform_tag()
    assert plat, 'no wheel tag for this machine'
    tag = plat.replace('.*', '11_0')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as zf:
        zf.writestr(
            'uv-0.10.4.data/scripts/uv',
            '#!/bin/sh\necho "uv-stub 0.10.4"\n',
        )
        zf.writestr(
            'uv-0.10.4.data/scripts/uvx',
            '#!/bin/sh\necho "uvx-stub"\n',
        )
    name = f'uv-0.10.4-py3-none-{tag}.whl'
    idx = FakeIndex(mode='ok', extra={'uv': {name: buf.getvalue()}}).start()
    try:
        result = _run_sources(
            tmp_path,
            'install_uv; echo "UV=$($HOME/.local/bin/uv 2>/dev/null)"',
            UV_DEFAULT_INDEX=idx.url,
        )
    finally:
        idx.stop()
    assert result.returncode == 0, result.stderr
    assert 'uv installed (from ' in result.stdout, result.stdout + result.stderr
    assert 'UV=uv-stub 0.10.4' in result.stdout, result.stdout + result.stderr
    home = tmp_path / 'home'
    assert (home / '.local' / 'bin' / 'uvx').exists()


@pytest.mark.unit
def test_install_uv_falls_back_to_the_official_installer(tmp_path):
    """A mirror with no uv wheel must not break the install: the
    astral.sh installer runs instead (curl is faked to capture it)."""
    idx = FakeIndex(mode='ok').start()  # no uv project on it
    # What `curl … astral.sh/…/install.sh | sh` gets: an installer that
    # lays down a runnable uv stub. Anything else is logged only.
    curl = (
        '#!/bin/bash\n'
        'echo "curl $*" >> "$FAKE_LOG"\n'
        'case "$*" in *astral.sh*) cat <<\'EOS\'\n'
        'mkdir -p "$HOME/.local/bin"\n'
        'printf \'#!/bin/sh\\necho uv-official\\n\' > "$HOME/.local/bin/uv"\n'
        'chmod +x "$HOME/.local/bin/uv"\n'
        'EOS\n'
        ';; esac\n'
    )
    log = tmp_path / 'curl.log'
    try:
        result = _run_sources(
            tmp_path,
            'install_uv',
            fakes=(('curl', curl),),
            FAKE_LOG=str(log),
            UV_DEFAULT_INDEX=idx.url,
        )
    finally:
        idx.stop()
    assert result.returncode == 0, result.stdout + result.stderr
    assert '[ok] uv installed' in result.stdout, result.stdout + result.stderr
    assert any(
        'astral.sh/uv' in c
        for c in log.read_text(encoding='utf-8').splitlines()
    )


@pytest.mark.unit
def test_check_only_does_not_time_the_mirrors(tmp_path):
    """start.sh runs ``install.sh --check-only`` on every boot. It installs
    nothing, yet it timed every package mirror first: seconds per start,
    and up to a timeout each when one is unreachable."""
    log = tmp_path / 'curl.log'
    curl = tmp_path / 'bin' / 'curl'
    curl.parent.mkdir()
    curl.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n', encoding='utf-8')
    curl.chmod(0o755)
    # As on a user's machine: the suite switches mirrors off, and an index
    # somebody chose is not timed either.
    env = {
        k: v
        for k, v in os.environ.items()
        if k != 'VIBE_SELLER_MIRROR'
        and not k.startswith(('UV_', 'PIP_', 'NPM_CONFIG_', 'npm_config_'))
        and not k.lower().endswith('_proxy')
    }
    env['PATH'] = f'{curl.parent}:{env["PATH"]}'
    subprocess.run(
        ['bash', str(INSTALL_SH), '--check-only'],
        env=env,
        capture_output=True,
        timeout=60,
    )
    asked = log.read_text(encoding='utf-8') if log.exists() else ''
    assert 'http' not in asked
