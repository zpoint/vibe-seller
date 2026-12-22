"""The project-local Claude Code CLI must actually run after an install.

Newer npm skips ``@anthropic-ai/claude-code``'s ``postinstall`` unless
install scripts are approved, leaving the ``bin/claude.exe`` stub that
answers every call with "claude native binary not installed" — and npm
still exits 0. These tests stand the package up on disk with a stub
that only answers once its ``install.cjs`` has run, and a ``node`` that
runs it, so the real subprocess calls are exercised end to end.
"""

import os
from pathlib import Path
import stat
import subprocess

import pytest

from app import claude_cli_install, download_sources

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(os.name == 'nt', reason='POSIX shell stubs'),
]


def _exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/sh\n' + body, encoding='utf-8')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _package(home: Path, *, install_works: bool = True) -> Path:
    """A claude-code package whose CLI answers only after install.cjs."""
    package = home.joinpath('node_modules', *claude_cli_install.PACKAGE)
    package.mkdir(parents=True)
    marker = package / 'native-installed'
    _exe(
        home / 'node_modules' / '.bin' / 'claude',
        f'[ -f "{marker}" ] || {{ echo "claude native binary not installed" >&2;'
        ' exit 1; }\necho "9.9.9 (Claude Code)"\n',
    )
    (package / 'install.cjs').write_text(
        '// placed by the test\n', encoding='utf-8'
    )
    if install_works:
        (package / 'install-effect').write_text(str(marker), encoding='utf-8')
    return package


@pytest.fixture
def fake_node(tmp_path, monkeypatch):
    """A `node` that "runs install.cjs": it creates the marker the stub
    waits for, when the package says the install step works."""
    node = _exe(
        tmp_path / 'bin' / 'node',
        '[ "$1" = install.cjs ] || exit 2\n'
        '[ -f install-effect ] && touch "$(cat install-effect)"\nexit 0\n',
    )
    monkeypatch.setattr(
        claude_cli_install.shutil,
        'which',
        lambda name: str(node) if name == 'node' else None,
    )
    return node


def test_a_cli_that_runs_is_left_alone(tmp_path, fake_node):
    package = _package(tmp_path)
    (package / 'native-installed').touch()
    assert claude_cli_install.finish(tmp_path) == 0


def test_the_skipped_install_step_is_run_and_the_cli_then_runs(
    tmp_path, fake_node, capsys
):
    """The case newer npm produces: stub in place, postinstall skipped."""
    _package(tmp_path)
    assert not claude_cli_install.runs(claude_cli_install.binary(tmp_path))
    assert claude_cli_install.finish(tmp_path) == 0
    assert claude_cli_install.runs(claude_cli_install.binary(tmp_path))
    assert 'install.cjs' in capsys.readouterr().out


def test_a_cli_that_still_does_not_run_fails_loudly(
    tmp_path, fake_node, capsys
):
    _package(tmp_path, install_works=False)
    assert claude_cli_install.finish(tmp_path) == 1
    assert 'does not run' in capsys.readouterr().err


def test_without_node_the_failure_is_reported_not_passed(
    tmp_path, monkeypatch, capsys
):
    _package(tmp_path)
    monkeypatch.setattr(claude_cli_install.shutil, 'which', lambda _n: None)
    assert claude_cli_install.finish(tmp_path) == 1
    assert 'does not run' in capsys.readouterr().err


def test_a_missing_cli_does_not_run(tmp_path):
    assert not claude_cli_install.runs(tmp_path / 'nope' / 'claude')


# ── which npm registry ───────────────────────────────────────────


def _no_proxy_decision(monkeypatch):
    monkeypatch.setattr(
        claude_cli_install, 'checked_download_env', lambda targets: {}
    )


def test_a_registry_the_user_chose_is_the_only_one(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', '')
    monkeypatch.setenv('npm_config_registry', 'https://npm.example.com/')
    assert claude_cli_install.registries() == ['https://npm.example.com/']


def test_with_extra_sources_off_npm_keeps_its_own_choice(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', 'off')
    monkeypatch.delenv('npm_config_registry', raising=False)
    monkeypatch.delenv('NPM_CONFIG_REGISTRY', raising=False)
    assert claude_cli_install.registries() == ['https://registry.npmjs.org/']


def test_the_quicker_registry_goes_first(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', '')
    monkeypatch.delenv('npm_config_registry', raising=False)
    monkeypatch.delenv('NPM_CONFIG_REGISTRY', raising=False)
    download_sources.reset_for_tests()
    monkeypatch.setattr(
        download_sources,
        'race',
        lambda urls, probe: sorted(urls, key=lambda u: 'npmmirror' not in u),
    )
    assert claude_cli_install.registries() == [
        download_sources.NPMMIRROR,
        'https://registry.npmjs.org/',
    ]
    download_sources.reset_for_tests()


def test_a_failed_install_is_tried_on_the_next_registry(monkeypatch):
    _no_proxy_decision(monkeypatch)
    regs = ['https://a.test/', 'https://b.test/']
    monkeypatch.setattr(claude_cli_install, 'registries', lambda: regs)
    ran = []

    def fake_run(argv, env, **_):
        ran.append(argv[-1])
        return subprocess.CompletedProcess(
            argv, 1 if argv[-1] == regs[0] else 0
        )

    monkeypatch.setattr(claude_cli_install.subprocess, 'run', fake_run)
    assert claude_cli_install.install(['npm', 'install', 'x']) == 0
    assert ran == regs


def test_one_registry_runs_the_command_unchanged(monkeypatch):
    _no_proxy_decision(monkeypatch)
    monkeypatch.setattr(
        claude_cli_install, 'registries', lambda: ['https://a.test/']
    )
    ran = []
    monkeypatch.setattr(
        claude_cli_install.subprocess,
        'run',
        lambda argv, env, **_: ran.append(argv)
        or subprocess.CompletedProcess(argv, 3),
    )
    assert claude_cli_install.install(['npm', 'install', 'x']) == 3
    assert ran == [['npm', 'install', 'x']]


# ── prepare beside the live CLI, then put it in place ─────────────────


def _fake_npm(tmp_path: Path, monkeypatch, mode: str = 'ok') -> Path:
    """An `npm install --prefix DIR --no-save SPEC` that lays down a CLI
    answering with SPEC — or fails, or never answers."""
    body = {
        'ok': (
            'prefix="$3"; spec="$5"\n'
            'mkdir -p "$prefix/node_modules/.bin" '
            '"$prefix/node_modules/@anthropic-ai/claude-code"\n'
            'printf \'#!/bin/sh\\necho "%s"\\n\' "$spec" '
            '> "$prefix/node_modules/.bin/claude"\n'
            'chmod +x "$prefix/node_modules/.bin/claude"\n'
            'echo "$spec" >> "$NPM_LOG"\n'
        ),
        'fail': 'echo "npm ERR! network ETIMEDOUT" >&2\nexit 1\n',
        'hang': 'sleep 30\n',
    }[mode]
    npm = _exe(tmp_path / 'npmbin' / 'npm', body)
    monkeypatch.setenv('NPM_LOG', str(tmp_path / 'npm.log'))
    monkeypatch.setattr(
        claude_cli_install.shutil,
        'which',
        lambda name: str(npm) if name == 'npm' else None,
    )
    monkeypatch.setattr(
        claude_cli_install, 'registries', lambda: ['https://r.test/']
    )
    monkeypatch.setattr(
        claude_cli_install, 'checked_download_env', lambda t: dict(os.environ)
    )
    monkeypatch.setattr(
        claude_cli_install.bundle, 'pinned_claude_version', lambda: '9.9.9'
    )
    return npm


def _live(home: Path, answer: str) -> None:
    _exe(home / 'node_modules' / '.bin' / 'claude', f'echo "{answer}"\n')


def _answer(home: Path) -> str:
    return subprocess.run(
        [str(claude_cli_install.binary(home))],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    ).stdout.strip()


def test_prepare_stages_a_running_cli_and_leaves_the_live_one_alone(
    tmp_path, monkeypatch
):
    _fake_npm(tmp_path, monkeypatch)
    home = tmp_path / 'home'
    _live(home, 'old')
    stage = claude_cli_install.stage_dir(home, '2.0.0')
    assert claude_cli_install.prepare(stage) == 0
    assert claude_cli_install.is_prepared(stage)
    assert _answer(stage) == '@anthropic-ai/claude-code@9.9.9'
    assert _answer(home) == 'old'


def test_a_prepare_that_fails_leaves_nothing_that_looks_prepared(
    tmp_path, monkeypatch
):
    _fake_npm(tmp_path, monkeypatch, 'fail')
    home = tmp_path / 'home'
    stage = claude_cli_install.stage_dir(home, '2.0.0')
    assert claude_cli_install.prepare(stage) != 0
    assert not claude_cli_install.is_prepared(stage)
    assert list(stage.parent.iterdir()) == []


def test_a_registry_that_never_answers_is_a_bounded_failure(
    tmp_path, monkeypatch
):
    """npm against a registry that accepts the connection and then
    says nothing: the prepare gives up at its bound, it does not hang
    the update check (nor outlive it as an orphan)."""
    _fake_npm(tmp_path, monkeypatch, 'hang')
    monkeypatch.setattr(claude_cli_install, 'NPM_TIMEOUT_SECONDS', 1.0)
    stage = claude_cli_install.stage_dir(tmp_path / 'home', '2.0.0')
    assert claude_cli_install.prepare(stage) == 124
    assert not claude_cli_install.is_prepared(stage)


def test_a_prepared_stage_is_not_fetched_again(tmp_path, monkeypatch):
    _fake_npm(tmp_path, monkeypatch)
    stage = claude_cli_install.stage_dir(tmp_path / 'home', '2.0.0')
    assert claude_cli_install.prepare(stage) == 0
    assert claude_cli_install.prepare(stage) == 0
    log = (tmp_path / 'npm.log').read_text(encoding='utf-8').splitlines()
    assert log == ['@anthropic-ai/claude-code@9.9.9']


def test_an_earlier_offers_stage_is_removed(tmp_path, monkeypatch):
    _fake_npm(tmp_path, monkeypatch)
    home = tmp_path / 'home'
    old = claude_cli_install.stage_dir(home, '1.5.0')
    assert claude_cli_install.prepare(old) == 0
    assert (
        claude_cli_install.prepare(claude_cli_install.stage_dir(home, '2.0.0'))
        == 0
    )
    assert not old.exists()


def test_putting_it_in_place_needs_no_npm(tmp_path, monkeypatch):
    """The switch only renames local directories: npm is gone by then
    and the live CLI still becomes the prepared one."""
    _fake_npm(tmp_path, monkeypatch)
    home = tmp_path / 'home'
    _live(home, 'old')
    stage = claude_cli_install.stage_dir(home, '2.0.0')
    assert claude_cli_install.prepare(stage) == 0
    monkeypatch.setattr(claude_cli_install.shutil, 'which', lambda n: None)

    def no_subprocess_but_the_cli(argv, *a, **k):
        assert Path(argv[0]).name == 'claude', argv
        return subprocess.CompletedProcess(argv, 0, '9.9.9', '')

    monkeypatch.setattr(
        claude_cli_install.subprocess, 'run', no_subprocess_but_the_cli
    )
    assert claude_cli_install.put_in_place(home, stage) == 0
    monkeypatch.undo()
    assert _answer(home) == '@anthropic-ai/claude-code@9.9.9'
    assert not stage.exists()
    # The replaced CLI is kept until the new version is known healthy:
    # a rollback brings it back with the old package.
    kept = claude_cli_install.previous_dir(home) / '.bin' / 'claude'
    assert (
        subprocess.run(
            [str(kept)], capture_output=True, text=True, encoding='utf-8'
        ).stdout.strip()
        == 'old'
    )
