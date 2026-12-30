"""In-place upgrade safety for the browser-use 0.12 → 0.13 migration.

Covers docs/browser-use-0.13-migration.md §8.4:
  (a) stale wrapper scripts are wiped on boot and regenerated to the
      0.13 shape on the next task launch,
  (c) a browser-use version mismatch is surfaced loudly at boot.
"""

from importlib.metadata import PackageNotFoundError
import logging
from pathlib import Path
from unittest import mock

import pytest

from app.browser import wrapper as wrapper_mod
from app.browser.bu_binary import HARNESS_VERSION
from app.browser.manager import warn_on_harness_version_mismatch
from app.browser.wrapper import (
    WRAPPER_FORMAT_MARKER,
    WRAPPER_FORMAT_VERSION,
    write_browser_use_wrapper,
)

_wipe_generated_wrappers = wrapper_mod.wipe_generated_wrappers

pytestmark = pytest.mark.unit


def _write_legacy_wrapper(bin_dir: Path, slug: str) -> Path:
    """Simulate a pre-0.13 (0.12-shaped) auto-generated wrapper left on
    disk by a previous version."""
    d = bin_dir / slug
    d.mkdir(parents=True)
    w = d / 'browser-use'
    w.write_text(
        '#!/usr/bin/env bash\n'
        f'# Auto-generated browser-use wrapper for store: {slug}\n'
        'exec "$REAL_BU" --session "$SESSION" --cdp-url "$WS" "$@"\n',
        encoding='utf-8',
    )
    return w


class TestWipeStaleWrappers:
    def test_wipes_generated_leaves_user_created(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        legacy = _write_legacy_wrapper(bin_dir, 'acme-store')
        # A user-created wrapper WITHOUT our header must be preserved.
        user_dir = bin_dir / 'my-custom'
        user_dir.mkdir(parents=True)
        user_wrapper = user_dir / 'browser-use'
        user_wrapper.write_text(
            '#!/usr/bin/env bash\necho custom\n', encoding='utf-8'
        )

        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()

        assert removed == 1
        assert not legacy.exists(), 'stale generated wrapper must be wiped'
        assert user_wrapper.exists(), 'user wrapper must be preserved'

    def test_regenerates_013_shape_after_wipe(self, tmp_path: Path):
        """After a wipe, the next task launch regenerates a 0.13-shaped
        wrapper (env injection, not --cdp-url/--session flags)."""
        bin_dir = tmp_path / 'bin'
        legacy = _write_legacy_wrapper(bin_dir, 'acme-store')
        assert '--cdp-url "$WS"' in legacy.read_text(
            encoding='utf-8'
        )  # old shape

        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            _wipe_generated_wrappers()

        # Regenerate via the real generator (write_task_browser_config's
        # per-launch path calls this).
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                'acme-store', 'ziniao', 9222, store_id='s1', slug='acme-store'
            )

        content = legacy.read_text(encoding='utf-8')
        assert 'export BU_NAME="$SESSION"' in content
        assert 'export BU_CDP_WS="ws://' in content
        assert '--cdp-url "$WS"' not in content  # old injection gone

    def test_no_bin_dir_is_noop(self, tmp_path: Path):
        with mock.patch(
            'app.browser.wrapper_files._BIN_DIR', tmp_path / 'missing'
        ):
            assert _wipe_generated_wrappers() == 0


class TestWipeOrphanedWrappers:
    """A wrapper must not outlive the store it was generated for.

    Version-only reaping kept current-format wrappers forever, including
    ones for deleted stores. Those hold a FROZEN proxy_port, and ports
    are re-allocated from the base every boot — so the number eventually
    lands on a live store. The orphan then finds the port already up,
    skips the start API (its dead store_id never 404s) and points
    BU_CDP_WS at another store's browser: wrong account, wrong downloads
    dir. Same cross-store hole wrapper v3 closed for aux sessions.
    """

    @staticmethod
    def _write_current(bin_dir: Path, slug: str, store_id: str) -> Path:
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                slug, 'ziniao', 9227, store_id=store_id, slug=slug
            )
        return bin_dir / slug / 'browser-use'

    def test_orphan_reaped_live_store_kept(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        live = self._write_current(bin_dir, 'live-store', 'store-live')
        orphan = self._write_current(bin_dir, 'dead-store', 'store-dead')
        assert f'{WRAPPER_FORMAT_MARKER} {WRAPPER_FORMAT_VERSION}' in (
            orphan.read_text(encoding='utf-8')
        )  # current format — version alone would never reap it

        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers({'store-live'})

        assert removed == 1
        assert live.exists(), 'live store wrapper must survive a restart'
        assert not orphan.exists(), 'deleted store wrapper must be reaped'
        assert not orphan.parent.exists(), 'empty dir should go too'

    def test_no_live_ids_means_version_only(self, tmp_path: Path):
        """Omitting the arg keeps the old behaviour — callers without a
        DB must never trigger a mass orphan-reap."""
        bin_dir = tmp_path / 'bin'
        w = self._write_current(bin_dir, 'some-store', 'store-x')
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            assert _wipe_generated_wrappers() == 0
        assert w.exists()

    def test_empty_live_set_never_reaps(self, tmp_path: Path):
        """No stores loaded reads as 'wrong/unloaded DB', not 'delete
        everything'. Guard against a caller handing us an empty set
        while a real task is using those wrappers."""
        bin_dir = tmp_path / 'bin'
        w = self._write_current(bin_dir, 'live-store', 'store-live')
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            assert _wipe_generated_wrappers(set()) == 0
        assert w.exists()

    def test_unattributable_wrapper_is_kept(self, tmp_path: Path):
        """No parseable store id (e.g. the store-less `_web` wrapper) →
        fail safe and keep it, even with an empty live set."""
        bin_dir = tmp_path / 'bin'
        d = bin_dir / '_web'
        d.mkdir(parents=True)
        w = d / 'browser-use'
        w.write_text(
            '#!/usr/bin/env bash\n'
            '# Auto-generated browser-use wrapper for store: _web\n'
            f'# {WRAPPER_FORMAT_MARKER} {WRAPPER_FORMAT_VERSION}\n'
            'curl http://127.0.0.1:7777/api/browser/web/start\n',
            encoding='utf-8',
        )
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            assert _wipe_generated_wrappers(set()) == 0
        assert w.exists()


class TestVersionAssertion:
    @pytest.mark.parametrize('installed', ['0.1.15', '0.1.17', '0.2.0rc1'])
    def test_warns_on_any_other_version(self, caplog, installed):
        with mock.patch(
            'app.browser.bu_binary.version', return_value=installed
        ):
            with caplog.at_level(logging.ERROR):
                ver = warn_on_harness_version_mismatch()
        assert ver == installed
        assert any(
            f'browser-harness {installed} is installed' in r.message
            for r in caplog.records
        )

    def test_ok_on_the_pinned_version(self, caplog):
        with mock.patch(
            'app.browser.bu_binary.version', return_value=HARNESS_VERSION
        ):
            with caplog.at_level(logging.ERROR):
                ver = warn_on_harness_version_mismatch()
        assert ver == HARNESS_VERSION
        assert not caplog.records

    def test_missing_package_is_handled(self, caplog):
        with mock.patch(
            'app.browser.bu_binary.version',
            side_effect=PackageNotFoundError('browser-harness'),
        ):
            with caplog.at_level(logging.ERROR):
                ver = warn_on_harness_version_mismatch()
        assert ver is None
        assert any('not installed' in r.message for r in caplog.records)


def _write_versioned_wrapper(bin_dir: Path, slug: str, version) -> Path:
    """Auto-generated wrapper carrying (or missing) a format-version tag.
    version=None → unmarked (pre-versioning, treated as 0)."""
    d = bin_dir / slug
    d.mkdir(parents=True, exist_ok=True)
    w = d / 'browser-use'
    tag = '' if version is None else f'# {WRAPPER_FORMAT_MARKER} {version}\n'
    w.write_text(
        '#!/usr/bin/env bash\n'
        f'# Auto-generated browser-use wrapper for store: {slug}\n'
        f'{tag}exec "$REAL_BU" "$@"\n',
        encoding='utf-8',
    )
    return w


class TestVersionAwareWipe:
    """Failure point 1 (mid-restart): boot must delete only OUTDATED
    wrappers — never the current version's own (else there's a
    wrapper-less window) and never a newer version's (rollback safety)."""

    def test_deletes_lower_keeps_current_and_future(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        older = _write_versioned_wrapper(
            bin_dir, 's-old', WRAPPER_FORMAT_VERSION - 1
        )
        unmarked = _write_versioned_wrapper(bin_dir, 's-unmarked', None)
        current = _write_versioned_wrapper(
            bin_dir, 's-cur', WRAPPER_FORMAT_VERSION
        )
        future = _write_versioned_wrapper(
            bin_dir, 's-future', WRAPPER_FORMAT_VERSION + 1
        )
        ud = bin_dir / 's-user'
        ud.mkdir(parents=True)
        user = ud / 'browser-use'
        user.write_text('#!/usr/bin/env bash\necho hi\n', encoding='utf-8')

        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()

        assert not older.exists(), 'older-version wrapper must be wiped'
        assert not unmarked.exists(), 'unmarked (pre-versioning) wiped'
        assert current.exists(), 'current wrapper must survive (no gap)'
        assert future.exists(), 'newer wrapper untouched (rollback safety)'
        assert user.exists(), 'user wrapper untouched'
        assert removed == 2

    def test_freshly_generated_wrapper_survives_boot(self, tmp_path: Path):
        """A wrapper written by the CURRENT generator carries the current
        format version and must NOT be wiped on the next boot."""
        bin_dir = tmp_path / 'bin'
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                'acme', 'ziniao', 9222, store_id='s1', slug='acme'
            )
        w = bin_dir / 'acme' / 'browser-use'
        assert (
            f'{WRAPPER_FORMAT_MARKER} {WRAPPER_FORMAT_VERSION}'
            in w.read_text(encoding='utf-8')
        )
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()
        assert removed == 0
        assert w.exists(), 'current generated wrapper must survive boot'


class TestV10DownloadsExportReap:
    """The v10 bump exists so C1's v9 wrappers (no VIBE_STORE_DOWNLOADS
    export) are reaped on boot and regenerated with it — a nightly that
    shipped C1's v9 must not keep its wrappers without the export
    forever."""

    def _write_c1_v9_wrapper(self, bin_dir: Path, slug: str) -> Path:
        """A wrapper in C1's v9 shape: auto-generated header, format
        marker 9, ownership-checked liveness — but NO
        VIBE_STORE_DOWNLOADS export (this PR's addition)."""
        d = bin_dir / slug
        d.mkdir(parents=True)
        w = d / 'browser-use'
        w.write_text(
            '#!/usr/bin/env bash\n'
            f'# Auto-generated browser-use wrapper for store: {slug}\n'
            f'# {WRAPPER_FORMAT_MARKER} 9\n'
            '# Do not edit — regenerated on session start.\n'
            '# (C1 v9 shape: ownership-checked liveness, no downloads env)\n'
            'exec "$REAL_BU" "$@"\n',
            encoding='utf-8',
        )
        return w

    def test_c1_v9_wrapper_is_wiped(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        w = self._write_c1_v9_wrapper(bin_dir, 'store-a')
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()
        assert removed == 1
        assert not w.exists()

    def test_generated_wrapper_is_v10_with_export(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                'store-a', 'chrome', 9222, store_id='s1', slug='store-a'
            )
        content = (bin_dir / 'store-a' / 'browser-use').read_text(
            encoding='utf-8'
        )
        # The current format, which is past v9 — so the v9 reap above
        # holds through every later bump.
        assert WRAPPER_FORMAT_VERSION >= 10
        assert f'{WRAPPER_FORMAT_MARKER} {WRAPPER_FORMAT_VERSION}' in content
        assert 'export VIBE_STORE_DOWNLOADS=' in content

    def test_negative_control_version_9_keeps_the_stale_wrapper(
        self, tmp_path: Path
    ):
        """If the version were left at 9, the stale C1 wrapper would
        SURVIVE the boot wipe — the exact collision the coordinator
        flagged."""
        bin_dir = tmp_path / 'bin'
        w = self._write_c1_v9_wrapper(bin_dir, 'store-a')
        with (
            mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir),
            mock.patch('app.browser.wrapper_files.WRAPPER_FORMAT_VERSION', 9),
        ):
            removed = _wipe_generated_wrappers()
        assert removed == 0
        assert w.exists()


class TestV11AgentHelpersReap:
    """The v11 bump exists so a v10 wrapper (no ``BH_AGENT_WORKSPACE``
    export, so the harness's own ``wait_for_load`` — which read a
    submitted form back as the form, and the agent submitted it again)
    is reaped on boot and regenerated with the export."""

    def test_a_v10_wrapper_is_wiped(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        w = _write_versioned_wrapper(bin_dir, 'store-a', 10)
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()
        assert removed == 1
        assert not w.exists()

    def test_generated_wrapper_is_v11_with_the_export(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                'store-a', 'chrome', 9222, store_id='s1', slug='store-a'
            )
        content = (bin_dir / 'store-a' / 'browser-use').read_text(
            encoding='utf-8'
        )
        # The current format, which is past v11 — so the v10 reap above
        # holds through every later bump.
        assert WRAPPER_FORMAT_VERSION >= 11
        assert f'{WRAPPER_FORMAT_MARKER} {WRAPPER_FORMAT_VERSION}' in content
        assert 'export BH_AGENT_WORKSPACE=' in content


class TestV12TelemetryOffReap:
    """The v12 bump exists so a v11 wrapper (no ``BH_TELEMETRY=0``, so
    the harness uploads every script and its output) is reaped on boot
    and regenerated with telemetry off."""

    def test_a_v11_wrapper_is_wiped(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        w = _write_versioned_wrapper(bin_dir, 'store-a', 11)
        with mock.patch('app.browser.wrapper_files._BIN_DIR', bin_dir):
            removed = _wipe_generated_wrappers()
        assert removed == 1
        assert not w.exists()

    def test_generated_wrapper_is_v12_with_telemetry_off(self, tmp_path: Path):
        bin_dir = tmp_path / 'bin'
        with mock.patch('app.browser.wrapper._BIN_DIR', bin_dir):
            write_browser_use_wrapper(
                'store-a', 'chrome', 9222, store_id='s1', slug='store-a'
            )
        content = (bin_dir / 'store-a' / 'browser-use').read_text(
            encoding='utf-8'
        )
        assert WRAPPER_FORMAT_VERSION >= 12
        assert 'export BH_TELEMETRY=0' in content
