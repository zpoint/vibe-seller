"""Tests for `vibe-seller upgrade` — the in-place CLI updater.

Covers the default (PyPI) path and the `--test-pypi --version` release-
candidate path. Network + subprocess are mocked, so these run offline.
"""

import io
import json
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from app import pip_update
from app.browser import chromium_engine
import app.cli as cli
import app.cli_upgrade as cli_upgrade

pytestmark = pytest.mark.unit


def _args(argv):
    return cli._build_parser().parse_args(argv)


class TestUpgradeArgParsing:
    def test_plain_upgrade_has_no_test_pypi(self):
        args = _args(['upgrade'])
        assert args.command == 'upgrade'
        assert args.test_pypi is False
        assert args.target_version is None

    def test_test_pypi_with_version(self):
        args = _args(['upgrade', '--test-pypi', '--version', '0.0.1.dev1'])
        assert args.test_pypi is True
        assert args.target_version == '0.0.1.dev1'

    def test_the_helpers_switch_only_flag(self):
        args = _args(['upgrade', '--prepared', '--version', '2.0.0'])
        assert args.prepared is True
        assert _args(['upgrade']).prepared is False


class _World:
    """A uv-tool install of 1.0.0 being upgraded. Every boundary the
    upgrade crosses — each prepare step, the package install, the move
    of the Claude Code CLI — is recorded in order, so a test can say
    what happened before what."""

    def __init__(self, tmp_path, monkeypatch):
        self.home = tmp_path
        self.events: list[tuple] = []
        self.fail_step: str | None = None
        self.install_rc = 0
        self.npm = True
        monkeypatch.setenv('VIBE_HOME', str(tmp_path))
        monkeypatch.setattr(cli, '_resolve_version', lambda: '1.0.0')
        monkeypatch.setattr(cli_upgrade.uv_tool, 'has_uv', lambda: True)
        monkeypatch.setattr(
            cli_upgrade.shutil,
            'which',
            lambda n: f'/usr/bin/{n}' if n != 'npm' or self.npm else None,
        )
        monkeypatch.setattr(cli_upgrade.uv_tool, 'unpin_receipt', lambda: False)
        monkeypatch.setattr(pip_update, 'latest_on_index', lambda: '2.0.0')
        monkeypatch.setattr(pip_update, 'prefetch_python', lambda: '/py')
        monkeypatch.setattr(cli, '_await_servers_upgraded', lambda *_: 0)
        self.prepared: set[str] = set()

        def step(name):
            def call(version, *a, **_k):
                self.events.append((name, version))
                if self.fail_step == name:
                    raise pip_update.PrefetchError(f'{name}: unreachable')
                if name == 'claude' and self.npm:
                    # Without npm the target's prepare has no CLI to
                    # stage (app/claude_cli_install.prepare).
                    self.prepared.add(version)

            return call

        monkeypatch.setattr(pip_update, 'warm', step('package'))
        monkeypatch.setattr(pip_update, 'pre_install_browser', step('browser'))
        monkeypatch.setattr(pip_update, 'prepare_claude_cli', step('claude'))
        monkeypatch.setattr(
            cli_upgrade.claude_cli_install,
            'is_prepared',
            lambda stage: stage.name in self.prepared,
        )

        def put_in_place(home, stage):
            self.events.append(('place', stage.name))
            return 0

        monkeypatch.setattr(
            cli_upgrade.claude_cli_install, 'put_in_place', put_in_place
        )

        def run(cmd, *a, **k):
            self.events.append(('install', tuple(cmd)))
            return MagicMock(returncode=self.install_rc)

        monkeypatch.setattr(cli_upgrade.uv_tool.subprocess, 'run', run)

    def names(self) -> list[str]:
        return [e[0] for e in self.events]

    def install(self) -> tuple:
        return next(e[1] for e in self.events if e[0] == 'install')


@pytest.fixture
def world(tmp_path, monkeypatch):
    return _World(tmp_path, monkeypatch)


class TestUpgradePreparesThenSwitches:
    """pip's rule for a whole install: a version is switched to only
    once ALL it needs is ready — the package, its Chromium, its Claude
    Code CLI. A person running `vibe-seller upgrade` watches the same
    steps the in-app update runs in the background."""

    def test_every_dependency_is_prepared_before_anything_is_switched(
        self, world
    ):
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 0
        assert world.names() == [
            'package',
            'browser',
            'claude',
            'install',
            'place',
        ]
        assert world.events[0] == ('package', '2.0.0')

    @pytest.mark.parametrize('failing', ['package', 'browser', 'claude'])
    def test_a_dependency_that_cannot_be_prepared_changes_nothing(
        self, world, failing, capsys
    ):
        world.fail_step = failing
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 1
        assert 'install' not in world.names()
        assert 'place' not in world.names()
        err = capsys.readouterr().err
        assert 'unreachable' in err
        assert 'Nothing was changed' in err

    def test_the_switch_is_offline_and_exact(self, world):
        """The package installs from the cache the prepare filled, with
        the interpreter it was resolved for: no network at switch."""
        cli_upgrade.cmd_upgrade(_args(['upgrade']))
        assert world.install() == (
            'uv',
            'tool',
            'install',
            '--force',
            '--offline',
            '--python',
            '/py',
            'vibe-seller==2.0.0',
        )

    def test_a_failed_package_switch_leaves_the_cli_alone(self, world):
        world.install_rc = 1
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 1
        assert 'place' not in world.names()

    def test_already_up_to_date_runs_nothing(self, world, monkeypatch, capsys):
        monkeypatch.setattr(pip_update, 'latest_on_index', lambda: '1.0.0')
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 0
        assert world.events == []
        assert 'already up to date' in capsys.readouterr().out

    def test_without_uv_nothing_runs(self, world, monkeypatch, capsys):
        monkeypatch.setattr(cli_upgrade.uv_tool, 'has_uv', lambda: False)
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 1
        assert world.events == []
        assert 'needs uv' in capsys.readouterr().err

    def test_without_npm_there_is_no_cli_to_move(self, world):
        world.npm = False
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 0
        assert world.names() == ['package', 'browser', 'claude', 'install']


class TestTheReplacedCli:
    """The switch keeps the CLI it replaced; who drops it depends on who
    could still roll the update back."""

    def _kept(self, world):
        kept = cli_upgrade.claude_cli_install.previous_dir(world.home)
        kept.mkdir(parents=True)
        return kept

    def test_a_finished_manual_upgrade_drops_it(self, world):
        kept = self._kept(world)
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 0
        assert not kept.exists()

    def test_the_helpers_switch_keeps_it_for_a_rollback(self, world):
        kept = self._kept(world)
        world.prepared.add('2.0.0')
        rc = cli_upgrade.cmd_upgrade(
            _args(['upgrade', '--prepared', '--version', '2.0.0'])
        )
        assert rc == 0
        assert kept.exists()


class TestThePreparedSwitch:
    """``upgrade --prepared --version X``: what the in-app update's
    detached helper runs, AFTER the update check prepared everything.
    It reads no network, so it has nothing to stall on."""

    def test_nothing_is_prepared_again(self, world):
        world.prepared.add('2.0.0')
        rc = cli_upgrade.cmd_upgrade(
            _args(['upgrade', '--prepared', '--version', '2.0.0'])
        )
        assert rc == 0
        assert world.names() == ['install', 'place']
        assert '--offline' in world.install()

    def test_an_unprepared_cli_fails_before_anything_changed(
        self, world, capsys
    ):
        rc = cli_upgrade.cmd_upgrade(
            _args(['upgrade', '--prepared', '--version', '2.0.0'])
        )
        assert rc == 1
        assert world.events == []
        assert 'not prepared' in capsys.readouterr().err


class TestCmdUpgradeTestPypi:
    def test_requires_version(self):
        with patch.object(cli.subprocess, 'run') as run:
            rc = cli_upgrade.cmd_upgrade(_args(['upgrade', '--test-pypi']))
        assert rc == 2
        run.assert_not_called()

    def test_requires_uv(self):
        args = _args(['upgrade', '--test-pypi', '--version', '0.0.1.dev1'])
        with patch.object(cli_upgrade.shutil, 'which', return_value=None):
            rc = cli_upgrade.cmd_upgrade(args)
        assert rc == 2

    def test_the_wheel_is_prepared_and_switched_like_any_release(
        self, world, monkeypatch
    ):
        """The downloaded wheel is a find-links source for every uv
        command of the upgrade, then it is an ordinary exact upgrade."""
        wheel = 'vibe_seller-0.0.1.dev2-py3-none-any.whl'
        meta = {
            'urls': [
                {'packagetype': 'sdist', 'url': 'https://x/pkg.tar.gz'},
                {'packagetype': 'bdist_wheel', 'url': f'https://x/{wheel}'},
            ]
        }
        responses = [
            io.BytesIO(json.dumps(meta).encode()),  # metadata fetch
            io.BytesIO(b'PK-fake-wheel-bytes'),  # wheel download
        ]
        monkeypatch.delenv('UV_FIND_LINKS', raising=False)
        links = []
        real_warm = pip_update.warm

        def warm(version, *a, **k):
            links.append(cli.os.environ.get('UV_FIND_LINKS', ''))
            return real_warm(version, *a, **k)

        monkeypatch.setattr(pip_update, 'warm', warm)
        with patch.object(cli.urllib.request, 'urlopen', side_effect=responses):
            args = _args(['upgrade', '--test-pypi', '--version', '0.0.1.dev2'])
            rc = cli_upgrade.cmd_upgrade(args)
        assert rc == 0
        assert world.events[0] == ('package', '0.0.1.dev2')
        assert world.install()[-1] == 'vibe-seller==0.0.1.dev2'
        assert links and links[0].startswith(cli_upgrade.tempfile.gettempdir())
        assert 'UV_FIND_LINKS' not in cli.os.environ

    def test_missing_wheel_returns_error(self):
        meta = {'urls': [{'packagetype': 'sdist', 'url': 'https://x/s.tgz'}]}
        with (
            patch.object(
                cli_upgrade.shutil, 'which', return_value='/usr/bin/uv'
            ),
            patch.object(
                cli.urllib.request,
                'urlopen',
                return_value=io.BytesIO(json.dumps(meta).encode()),
            ),
            patch.object(cli.subprocess, 'run') as run,
        ):
            args = _args(['upgrade', '--test-pypi', '--version', '0.0.1.dev9'])
            rc = cli_upgrade.cmd_upgrade(args)
        assert rc == 1  # no bdist_wheel in urls
        run.assert_not_called()


class TestUpgradeWaitsForTheServer:
    """`vibe-seller upgrade` does not finish while the old code serves:
    it waits for each server it started to come back on the new version
    (the server restarts itself — app/upgrade_restart.py)."""

    PORT = 7899

    @pytest.fixture(autouse=True)
    def _home(self, tmp_path, monkeypatch):
        monkeypatch.setenv('VIBE_HOME', str(tmp_path))
        (tmp_path / 'pids').mkdir()
        (tmp_path / 'pids' / f'backend_{self.PORT}.pid').write_text(
            '4242', encoding='utf-8'
        )
        monkeypatch.setattr(cli, '_pid_alive', lambda p: p == 4242)
        monkeypatch.setattr(cli, '_new_cli_version', lambda: '2.0.0')
        monkeypatch.setattr(cli.time, 'sleep', lambda _s: None)
        # A fake clock: each probe advances it, so the waits are bounded.
        clock = iter(range(0, 100_000, 1))
        monkeypatch.setattr(cli.time, 'monotonic', lambda: next(clock))

    def _serve(self, monkeypatch, *bodies):
        """Probe answers in order; the last one repeats."""
        seq = list(bodies)
        monkeypatch.setattr(
            cli,
            '_probe_version',
            lambda _port: seq.pop(0) if len(seq) > 1 else seq[0],
        )

    def test_returns_once_the_server_runs_the_new_version(
        self, monkeypatch, capsys
    ):
        self._serve(
            monkeypatch,
            {'version': '1.0.0', 'pending_version': None},
            {'version': '1.0.0', 'pending_version': '2.0.0'},
            None,  # mid-restart: nothing answering
            {'version': '2.0.0', 'pending_version': None},
        )
        assert cli._await_servers_upgraded('1.0.0') == 0
        assert 'now running 2.0.0' in capsys.readouterr().out

    def test_a_server_already_restarting_is_still_waited_for(
        self, monkeypatch, capsys
    ):
        """The server's own watcher saw the new install first and was
        mid-restart when this command looked: its pid is alive, it just
        doesn't answer yet. The upgrade must wait for it, not report
        "no server" and return while it is still booting."""
        self._serve(
            monkeypatch,
            None,  # already restarting at the first look
            None,
            {'version': '2.0.0', 'pending_version': None},
        )
        assert cli._await_servers_upgraded('1.0.0') == 0
        out = capsys.readouterr().out
        assert 'restart onto 2.0.0' in out
        assert 'now running 2.0.0' in out

    def test_a_server_that_never_picks_it_up_fails_the_upgrade(
        self, monkeypatch, capsys
    ):
        self._serve(monkeypatch, {'version': '1.0.0', 'pending_version': None})
        assert cli._await_servers_upgraded('1.0.0') == 1
        assert f'vibe-seller stop --port {self.PORT}' in capsys.readouterr().err

    def test_draining_for_running_tasks_is_reported_not_failed(
        self, monkeypatch, capsys
    ):
        self._serve(
            monkeypatch, {'version': '1.0.0', 'pending_version': '2.0.0'}
        )
        assert cli._await_servers_upgraded('1.0.0') == 0
        assert 'restarts onto 2.0.0 by itself' in capsys.readouterr().out

    def test_a_server_too_old_to_restart_itself_gets_the_command(
        self, monkeypatch, capsys
    ):
        self._serve(monkeypatch, {'version': '1.0.0'})
        assert cli._await_servers_upgraded('1.0.0') == 0
        assert f'vibe-seller stop --port {self.PORT}' in capsys.readouterr().out

    def test_nothing_to_wait_for_when_the_version_did_not_change(
        self, monkeypatch
    ):
        monkeypatch.setattr(cli, '_new_cli_version', lambda: '1.0.0')
        self._serve(monkeypatch, {'version': '1.0.0', 'pending_version': None})
        assert cli._await_servers_upgraded('1.0.0') == 0

    def test_no_running_server_runs_nothing(self, tmp_path, monkeypatch):
        (tmp_path / 'pids' / f'backend_{self.PORT}.pid').unlink()
        with patch.object(cli.subprocess, 'run') as run:
            assert cli._await_servers_upgraded('1.0.0') == 0
        run.assert_not_called()


class TestUpgradeVersionFlag:
    """`--version X` means "install X", on the ordinary path too.

    The mechanics of an exact install — the pinned argv, the receipt
    repair that has to follow it — are `app/uv_tool.py`'s and are tested
    there. What belongs here is the routing, because a `--version` that
    is silently ignored is the bug: the command looks pinned, the apply
    installs the newest thing in the index, and the update record
    describes a version nobody installed.
    """

    def test_the_flag_selects_the_exact_install(self, world, monkeypatch):
        monkeypatch.setattr(pip_update, 'latest_on_index', lambda: '99.0.3')
        assert (
            cli_upgrade.cmd_upgrade(_args(['upgrade', '--version', '99.0.2']))
            == 0
        )
        assert world.events[0] == ('package', '99.0.2')
        assert world.install()[-1] == 'vibe-seller==99.0.2'

    def test_without_the_flag_the_index_answers(self, world):
        assert cli_upgrade.cmd_upgrade(_args(['upgrade'])) == 0
        assert world.install()[-1] == 'vibe-seller==2.0.0'


class TestHeavyCommandsLoadWhenRun:
    """`upgrade` and `install-browser` load the app's config and the
    browser engine; `app/cli.py` reaches them by name only when they run,
    and still routes them."""

    def test_upgrade_is_routed_to_its_module(self, monkeypatch):
        monkeypatch.setattr(cli_upgrade, 'cmd_upgrade', lambda args: 7)
        assert cli.main(['upgrade']) == 7

    def test_install_browser_is_routed_to_the_engine(self, monkeypatch):
        monkeypatch.setattr(chromium_engine, 'install_foreground', lambda: 5)
        assert cli.main(['install-browser']) == 5

    def test_the_cli_module_does_not_load_them(self):
        code = (
            'import sys, app.cli\n'
            "bad = [m for m in ('app.cli_upgrade', 'app.pip_update', "
            "'app.config', 'app.browser.chromium_engine') if m in sys.modules]\n"
            'assert not bad, bad\n'
        )
        subprocess.run([sys.executable, '-c', code], check=True)
