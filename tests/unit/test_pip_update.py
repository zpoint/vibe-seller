"""Tests for the pip path's mechanics: what commands get built, and what
they are allowed to touch.

The two hazards this module exists to make impossible are an update that
applies itself during the *prefetch* (#244 found that live) and an apply
that needs the network at 03:00, so the tests are about argument
construction and about which interpreter reaches which install.
"""

from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

import app.pip_update as pu

pytestmark = pytest.mark.unit


def _done(code=0, out='', err=''):
    return pu.subprocess.CompletedProcess(['x'], code, out, err)


class TestApplyCommand:
    def test_the_gate_and_the_apply_differ_by_one_flag(self, bundle_home):
        """The whole safety of "ready means it will work offline" rests
        on the dry run being THE SAME command. Two builders would drift
        within a release."""
        real = pu.apply_command('0.3.2')
        dry = pu.apply_command('0.3.2', dry_run=True)
        assert dry.count('--dry-run') == 1
        assert [a for a in dry if a != '--dry-run'] == real

    def test_the_apply_is_offline_and_pins_the_target(self, bundle_home):
        argv = pu.apply_command('0.3.2')
        assert '--offline' in argv
        assert '--no-index' not in argv
        assert argv[-1] == 'vibe-seller==0.3.2'
        assert '--reinstall-package' in argv
        # The bundle's wheel set is a second LOCAL source, so a package
        # the tray needs (and the wheel does not declare) resolves the
        # same way BuildRuntimeEnv installed it.
        assert '--find-links' in argv
        assert argv[argv.index('--find-links') + 1] == str(
            bundle_home / 'wheels'
        )
        # It installs into THIS venv, named explicitly — never whatever
        # `uv` decides is the default environment.
        assert argv[argv.index('--python') + 1] == pu.sys.executable

    def test_the_bundle_uv_does_it_not_one_from_path(self, bundle_home):
        assert pu.uv_binary() == str(bundle_home / 'uv.exe')
        assert pu.apply_command('0.3.2')[0] == str(bundle_home / 'uv.exe')

    def test_a_missing_bundled_uv_closes_the_pip_path(self, bundle_home):
        """Without {app}\\uv.exe there is no way to know which resolver
        would run, so there is no pip path at all. The command it would
        have run still names the bundle's uv, never a uv off PATH that
        could resolve differently."""
        (bundle_home / 'uv.exe').unlink()
        assert pu.available() is False
        assert pu.apply_command('0.3.2')[0] == str(bundle_home / 'uv.exe')


class TestPrefetchInterpreter:
    """Regression for the bug #244 found live: `uv tool run --python <the
    tool venv's own python>` installs INTO that venv, so the prefetch
    moved the running tool to the target and the restart watcher applied
    an update nobody asked for."""

    def test_windows_uses_the_bundled_base_python(self, bundle_home):
        assert pu.prefetch_python() == str(
            bundle_home / 'python' / 'python.exe'
        )
        assert pu.prefetch_python() != pu.sys.executable

    def test_a_missing_base_python_refuses_to_guess(self, bundle_home):
        (bundle_home / 'python' / 'python.exe').unlink()
        with pytest.raises(pu.PrefetchError, match='base python is missing'):
            pu.prefetch_python()

    def test_unix_never_hands_over_the_tool_venv_interpreter(self, monkeypatch):
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        chosen = pu.prefetch_python()
        assert chosen != pu.sys.executable
        assert not Path(chosen).is_relative_to(Path(pu.sys.prefix))

    def test_unix_prefers_the_base_executable_outside_the_venv(
        self, monkeypatch, tmp_path
    ):
        prefix = tmp_path / 'toolvenv'
        prefix.mkdir()
        real = tmp_path / 'uv-python'
        real.write_text('', encoding='utf-8')
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(pu.sys, 'prefix', str(prefix))
        monkeypatch.setattr(pu.sys, '_base_executable', str(real))
        assert pu.prefetch_python() == str(real.resolve())

    def test_unix_finds_a_bare_python3_when_the_versioned_name_is_absent(
        self, monkeypatch, tmp_path
    ):
        prefix = tmp_path / 'toolvenv'
        prefix.mkdir()
        base = tmp_path / 'basepy' / 'bin'
        base.mkdir(parents=True)
        (base / 'python3').write_text('', encoding='utf-8')
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(pu.sys, 'prefix', str(prefix))
        monkeypatch.setattr(pu.sys, 'base_prefix', str(tmp_path / 'basepy'))
        monkeypatch.delattr(pu.sys, '_base_executable', raising=True)
        assert pu.prefetch_python() == str((base / 'python3').resolve())

    def test_unix_fails_closed_with_nothing_outside_the_venv(
        self, monkeypatch, tmp_path
    ):
        prefix = tmp_path / 'venv'
        bin_dir = prefix / 'bin'
        bin_dir.mkdir(parents=True)
        (bin_dir / 'python3').write_text('', encoding='utf-8')
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(pu.sys, 'prefix', str(prefix))
        monkeypatch.setattr(pu.sys, 'base_prefix', str(prefix))
        monkeypatch.setattr(
            pu.sys, '_base_executable', str(bin_dir / 'python3')
        )
        with pytest.raises(pu.PrefetchError, match='refusing to use'):
            pu.prefetch_python()


class TestWarm:
    def test_the_pin_resolves_in_an_ephemeral_env(self, monkeypatch):
        ran = []
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: ran.append(argv) or _done()
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        pu.warm('0.9.0')
        assert ran[0][:3] == [pu.uv_binary(), 'tool', 'run']
        assert ran[0][ran[0].index('--from') + 1] == 'vibe-seller==0.9.0'
        assert ran[0][ran[0].index('--python') + 1] == pu.prefetch_python()
        assert ran[0][-2:] == ['vibe-seller', '--version']

    def test_a_fetch_failure_names_the_version(self, monkeypatch):
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: _done(1, err='no such version')
        )
        with pytest.raises(pu.PrefetchError, match='0.9.0'):
            pu.warm('0.9.0')

    def test_a_prefetch_that_moved_the_install_is_fatal(self, monkeypatch):
        """The whole point of the interpreter rules above, stated as a
        check rather than only as a construction."""
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(pu, '_run', lambda argv, timeout: _done())
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.9.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        with pytest.raises(pu.PrefetchError, match='never apply itself'):
            pu.warm('0.9.0')


class TestBrowser:
    def test_posix_installs_the_targets_browser_from_its_own_env(
        self, monkeypatch
    ):
        """The Chromium revision is fixed by the TARGET's Playwright, so
        the target's CLI is what has to fetch it — and doing it here is
        what keeps the restart free of a 150 MB download."""
        ran = []
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: ran.append(argv) or _done()
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        pu.pre_install_browser('0.9.0')
        assert ran[0][-2:] == ['vibe-seller', 'install-browser']
        assert ran[0][ran[0].index('--from') + 1] == 'vibe-seller==0.9.0'

    def test_a_failed_browser_fetch_fails_the_prepare(self, monkeypatch):
        """A dependency of the target that is not there is an update that
        is not ready: the restart must never be the one to download it."""
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: _done(1, err='cdn down')
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        with pytest.raises(pu.PrefetchError, match='cdn down'):
            pu.pre_install_browser('0.9.0')

    def test_a_step_that_never_answers_fails_the_prepare(self, monkeypatch):
        """A stalled download (an npm registry that accepts the
        connection and never answers) is a failed step at the prefetch
        bound, not a hang."""
        monkeypatch.setattr(pu.sys, 'platform', 'linux')

        def hangs(argv, timeout):
            raise subprocess.TimeoutExpired(argv, timeout)

        monkeypatch.setattr(pu, '_run', hangs)
        with pytest.raises(pu.PrefetchError, match='no answer within'):
            pu.prepare_claude_cli('0.9.0', Path('/home'))

    def test_windows_needs_no_browser_fetch(self, bundle_home, monkeypatch):
        """The browser is part of the bundle, and the fingerprint already
        proved this release did not change it."""
        calls = []
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: calls.append(argv)
        )
        pu.pre_install_browser('0.3.2')
        assert calls == []

    def test_rollback_insurance_warms_the_running_version(self, monkeypatch):
        ran = []
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: ran.append(argv) or _done()
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        pu.keep_rollback_warm()
        assert ran[0][ran[0].index('--from') + 1] == 'vibe-seller==0.8.0'

    def test_the_insurance_never_breaks_the_cycle(self, monkeypatch):
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: _done(1, err='cold')
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        pu.keep_rollback_warm()  # logged, not raised

    def test_the_bundle_wheels_make_warming_pointless(
        self, bundle_home, monkeypatch
    ):
        """Right after an install, ``{app}\\wheels`` still holds the
        version that is running: the rollback can be offline from the
        bundle alone, so there is nothing to fetch."""
        version = '0.1.0'
        monkeypatch.setattr(pu, 'get_version', lambda: version)
        (
            bundle_home / 'wheels' / f'vibe_seller-{version}-py3-none-any.whl'
        ).write_bytes(b'')
        with patch.object(pu, '_run') as run:
            pu.keep_rollback_warm()
        run.assert_not_called()

    def test_after_one_pip_update_the_bundle_no_longer_covers_it(
        self, bundle_home, monkeypatch
    ):
        """Review 2 MUST 1, at the source of the bug: 0.1.0 -> 0.3.2 by
        pip put 0.3.2 in the CACHE and nowhere in ``{app}\\wheels``, so a
        later failed update could only roll back offline if this cycle
        warmed what is running now."""
        monkeypatch.setattr(pu, 'get_version', lambda: '0.3.2')
        (
            bundle_home / 'wheels' / 'vibe_seller-0.1.0-py3-none-any.whl'
        ).write_bytes(b'')
        ran = []
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: ran.append(argv) or _done()
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.3.2'
        )
        pu.keep_rollback_warm()
        assert ran and 'vibe-seller==0.3.2' in ' '.join(ran[0])


class TestOfflineGate:
    def test_a_clean_dry_run_is_a_pass(self, bundle_home, monkeypatch):
        monkeypatch.setattr(pu, '_run', lambda argv, timeout: _done())
        assert pu.offline_apply_proven('0.3.2') is None

    def test_a_cold_cache_says_why(self, bundle_home, monkeypatch):
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: _done(1, err='unreachable')
        )
        reason = pu.offline_apply_proven('0.3.2')
        assert reason and 'not be complete' in reason
        assert 'unreachable' in reason

    def test_the_gate_dry_runs_the_apply_command(
        self, bundle_home, monkeypatch
    ):
        seen = []
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: seen.append(argv) or _done()
        )
        pu.offline_apply_proven('0.3.2')
        assert seen[0] == pu.apply_command('0.3.2', dry_run=True)


class TestRecord:
    def test_no_record_is_no_opinion(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pu, 'updates_dir', lambda: tmp_path)
        assert pu.read_record() is None
        assert pu.record_mtime() == 0.0

    def test_a_written_record_reads_back(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pu, 'updates_dir', lambda: tmp_path)
        pu.write_record({'status': 'ok', 'to': '0.3.2'})
        assert pu.read_record()['to'] == '0.3.2'
        assert pu.record_mtime() > 0

    def test_marking_reported_is_idempotent_and_persistent(
        self, tmp_path, monkeypatch
    ):
        """One failure is counted once, however many boots it takes to
        recover."""
        monkeypatch.setattr(pu, 'updates_dir', lambda: tmp_path)
        pu.write_record({'status': 'failed', 'reported': False})
        pu.mark_record_reported()
        assert pu.read_record()['reported'] is True
        pu.mark_record_reported()
        assert pu.read_record()['reported'] is True

    def test_a_corrupt_record_is_read_as_absent(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pu, 'updates_dir', lambda: tmp_path)
        (tmp_path / 'last.json').write_text('{not json', encoding='utf-8')
        assert pu.read_record() is None

    def test_the_record_words_are_the_helpers(self):
        """app/pip_apply_helper.py repeats them as literals because it
        cannot import this package; this is the seam that pins it."""
        import app.pip_apply_helper as h  # noqa: PLC0415

        assert (pu.ROLLED_BACK, pu.STATUS_OK, pu.STATUS_FAILED) == (
            h.STATUS_ROLLED_BACK,
            h.STATUS_OK,
            h.STATUS_FAILED,
        )


class TestFindLinks:
    """The apply may see exactly what the prefetch was allowed to see.

    uv treats a `--find-links` FLAG as the whole answer, not as an
    addition to `UV_FIND_LINKS` — measured on the bundled uv 0.5.18 on
    the Windows host: the env alone resolves the wheel, env plus one
    flag does not. So a command that names only the bundle's own wheel
    set loses whatever the environment configured, the offline dry run
    refuses, and the pip path silently becomes the ~700 MB installer
    for every release on every machine that mirrors PyPI that way.
    """

    def test_the_environment_sources_come_first(
        self, bundle_home, monkeypatch, tmp_path
    ):
        monkeypatch.setenv(
            'UV_FIND_LINKS', f'{tmp_path}/mirror,{tmp_path}/dist'
        )
        argv = pu.apply_command('0.3.2', dry_run=True)
        links = [argv[i + 1] for i, a in enumerate(argv) if a == '--find-links']
        assert links == [
            f'{tmp_path}/mirror',
            f'{tmp_path}/dist',
            f'{bundle_home}/wheels',
        ], links
        # One flag per source: a single flag with a joined value would
        # be read as one nonexistent directory.
        assert argv.count('--find-links') == 3

    def test_no_environment_means_only_the_bundle(
        self, bundle_home, monkeypatch
    ):
        monkeypatch.delenv('UV_FIND_LINKS', raising=False)
        argv = pu.apply_command('0.3.2')
        assert argv.count('--find-links') == 1
        assert argv[argv.index('--find-links') + 1] == f'{bundle_home}/wheels'

    def test_blank_and_padded_entries_are_not_sources(
        self, bundle_home, monkeypatch, tmp_path
    ):
        monkeypatch.setenv('UV_FIND_LINKS', f' {tmp_path}/a ,, ')
        assert pu.find_links() == [f'{tmp_path}/a', f'{bundle_home}/wheels']

    def test_the_gate_and_the_apply_agree(self, bundle_home, monkeypatch):
        """`offline_apply_proven` proves the command `apply` runs; a
        difference of sources would make the promise about a command
        nobody executes."""
        monkeypatch.setenv('UV_FIND_LINKS', '/srv/mirror')
        gate = pu.apply_command('0.3.2', dry_run=True)
        real = pu.apply_command('0.3.2')
        assert [a for a in gate if a != '--dry-run'] == real
        assert gate.count('--find-links') == real.count('--find-links') == 2


class TestClaudeCli:
    def test_the_targets_own_cli_is_prepared_beside_the_running_one(
        self, monkeypatch
    ):
        """The target's CLI (its pin) is installed into a staging
        directory under ``updates/``, never into the live one."""
        ran = []
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: ran.append(argv) or _done()
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        pu.prepare_claude_cli('0.9.0', Path('/home'))
        assert ran[0][ran[0].index('--from') + 1] == 'vibe-seller==0.9.0'
        assert ran[0][-4:] == [
            'vibe-seller',
            'prepare-claude-cli',
            '--into',
            str(Path('/home/updates/claude-cli/0.9.0')),
        ]

    def test_a_cli_that_cannot_be_prepared_fails_the_prepare(self, monkeypatch):
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(
            pu,
            '_run',
            lambda argv, timeout: _done(1, err='ETIMEDOUT registry'),
        )
        with pytest.raises(pu.PrefetchError, match='ETIMEDOUT'):
            pu.prepare_claude_cli('0.9.0', Path('/home'))

    def test_windows_prepares_no_cli(self, bundle_home, monkeypatch):
        calls = []
        monkeypatch.setattr(
            pu, '_run', lambda argv, timeout: calls.append(argv)
        )
        pu.prepare_claude_cli('0.3.2', Path('/home'))
        assert calls == []

    def test_one_list_of_steps_in_order(self):
        """The in-app update and `vibe-seller upgrade` read the same
        list; a dependency added to one is added to both."""
        names = [n for n, _ in pu.prepare_steps('0.9.0', Path('/home'))]
        assert names == [
            'fetch the release',
            'pre-install its browser',
            'prepare its Claude Code CLI',
        ]


class TestTheRootErrorIsReported:
    """A failed step is recorded with ITS OWN error. Measured: npm could
    not reach its registry, the uv run was retried on a second package
    index, and the retry's unrelated error ("Failed to read
    `--find-links` directory") became the recorded reason."""

    NPM = (
        'npm error code ECONNREFUSED\n'
        'npm error network request to http://127.0.0.1:9/ failed\n'
    )

    def _two_indexes(self, monkeypatch, results):
        monkeypatch.setattr(pu.sys, 'platform', 'linux')
        monkeypatch.setattr(pu, 'is_windows_bundle', lambda: False)
        monkeypatch.setattr(pu, 'uv_binary', lambda: '/usr/bin/uv')
        monkeypatch.setattr(pu, 'prefetch_python', lambda: '/usr/bin/py')
        monkeypatch.setattr(
            pu.download_sources, '_tries', lambda: ['https://a/', 'https://b/']
        )
        monkeypatch.setattr(
            pu.download_sources, 'pypi_install_env', lambda index: {}
        )
        monkeypatch.setattr(pu.download_sources, 'forget', lambda kind: None)
        queue = list(results)
        monkeypatch.setattr(
            pu.subprocess, 'run', lambda argv, **kw: queue.pop(0)
        )

    def test_a_retry_on_another_index_never_replaces_the_cause(
        self, monkeypatch
    ):
        self._two_indexes(
            monkeypatch,
            [
                subprocess.CompletedProcess(
                    [], 1, '==> npm install\n', self.NPM
                ),
                subprocess.CompletedProcess(
                    [], 2, '', 'error: Failed to read `--find-links` directory'
                ),
            ],
        )
        with pytest.raises(pu.PrefetchError) as err:
            pu.prepare_claude_cli('0.9.0', Path('/home'))
        assert 'ECONNREFUSED' in str(err.value)
        assert 'find-links' not in str(err.value)

    def test_progress_on_stdout_does_not_push_the_error_out(self):
        done = subprocess.CompletedProcess(
            [], 1, '==> npm install x\n' * 200, self.NPM
        )
        assert 'ECONNREFUSED' in pu._tail(done)

    def test_a_retry_that_works_is_the_answer(self, monkeypatch):
        self._two_indexes(
            monkeypatch,
            [
                subprocess.CompletedProcess([], 1, '', 'mirror lags'),
                subprocess.CompletedProcess([], 0, 'ok', ''),
            ],
        )
        monkeypatch.setattr(
            pu.upgrade_restart, 'installed_version', lambda: '0.8.0'
        )
        monkeypatch.setattr(pu, 'get_version', lambda: '0.8.0')
        pu.prepare_claude_cli('0.9.0', Path('/home'))
