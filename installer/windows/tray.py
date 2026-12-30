"""Vibe Seller system-tray launcher for native Windows.

Ollama-style UX: this runs on login (registered in the Startup
folder by the installer — the menu's "Start at login" item switches
that off again), starts the Vibe Seller server in the background,
and shows a tray icon with Open UI / Restart / Start at login / Quit.

It is intentionally thin — all server lifecycle goes through the
existing ``vibe-seller`` CLI (``start`` daemonises via subprocess,
``stop`` tears the daemon down), so the tray never owns process
management itself. That keeps one code path for daemon start/stop
across every platform.

Launched via the bundled ``pythonw.exe`` (no console window):

    pythonw.exe tray.py

Dependencies (pystray, Pillow) ship in the installer's wheel bundle
and are installed into the runtime venv at install time — they are
NOT runtime dependencies of the core package.
"""

from __future__ import annotations

import ctypes
import locale
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

try:
    import tkinter as tk
except Exception:  # noqa: BLE001 — dialogs fall back to a message box
    tk = None

import autostart  # local sibling module (bundled alongside tray.py)
import dialogs  # local sibling module (bundled alongside tray.py)
from PIL import Image, ImageDraw
import pystray

from app import netinfo, windows_update
from app.version import get_version

PORT = int(os.environ.get('VIBE_SELLER_PORT', '7777'))
URL = f'http://127.0.0.1:{PORT}'
HEALTH_URL = f'{URL}/api/health'

# The installer sets VIBE_SELLER_HOME to the install dir; fall back to
# this file's parent so a dev run still works.
INSTALL_DIR = Path(os.environ.get('VIBE_SELLER_HOME', Path(__file__).parent))
LOG_PATH = (
    Path(os.environ.get('LOCALAPPDATA', Path.home()))
    / 'vibe-seller'
    / 'logs'
    / 'tray.log'
)

LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
)
logger = logging.getLogger('vibe-seller-tray')


def _system_is_chinese() -> bool:
    """True if the OS UI language is Chinese (so the tray matches it)."""
    try:
        if sys.platform == 'win32':
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return (lid & 0x3FF) == 0x04  # LANG_CHINESE
    except Exception:  # noqa: BLE001 — fall back to locale
        pass
    try:
        loc = (locale.getlocale()[0] or '').lower()
    except (ValueError, TypeError):
        loc = ''
    return 'zh' in loc or 'chinese' in loc


_STRINGS = {
    'en': {
        'open': 'Open Vibe Seller',
        'restart': 'Restart server',
        'update': 'Check for updates',
        'autostart': 'Start at login',
        'autostart_fail_title': 'Vibe Seller — start at login',
        'autostart_fail': 'Could not change "Start at login":\n{err}',
        'lan': 'Copy LAN address',
        'quit': 'Quit',
        'latest': "You're on the latest version ({v}).",
        'updating': 'Downloading v{v} — the installer will open to '
        'finish the update.',
        'updating_includes': 'This update includes: {versions}.',
        'whats_new': "What's new",
        'fail_title': 'Vibe Seller — update failed',
        'fail': '{err}\n\nDownload manually:\n{url}',
        'lan_title': 'Vibe Seller — LAN address',
        'lan_intro': 'Open from other devices on this network\n'
        '(hostname copied to clipboard):',
        'copy': 'Copy',
        'ok': 'OK',
    },
    'zh': {
        'open': '打开 Vibe Seller',
        'restart': '重启服务',
        'update': '检查更新',
        'autostart': '开机自动启动',
        'autostart_fail_title': 'Vibe Seller —— 开机自动启动',
        'autostart_fail': '无法更改"开机自动启动"：\n{err}',
        'lan': '复制局域网地址',
        'quit': '退出',
        'latest': '已是最新版本（{v}）。',
        'updating': '正在下载 v{v} —— 安装程序将打开以完成更新。',
        'updating_includes': '本次更新包含：{versions}。',
        'whats_new': '更新内容',
        'fail_title': 'Vibe Seller —— 更新失败',
        'fail': '{err}\n\n请手动下载：\n{url}',
        'lan_title': 'Vibe Seller —— 局域网地址',
        'lan_intro': '局域网内其他设备可访问\n（主机名已复制到剪贴板）：',
        'copy': '复制',
        'ok': '确定',
    },
}
_LANG = 'zh' if _system_is_chinese() else 'en'


def _t(key: str, **kw: object) -> str:
    return _STRINGS[_LANG][key].format(**kw)


def _vibe_seller_exe() -> str:
    """Path to the bundled venv's ``vibe-seller`` console script."""
    candidate = INSTALL_DIR / '.venv' / 'Scripts' / 'vibe-seller.exe'
    if candidate.exists():
        return str(candidate)
    # Dev fallback: rely on PATH.
    return 'vibe-seller'


def _run_cli(*args: str) -> int:
    """Invoke the vibe-seller CLI, no console window."""
    flags = 0
    if sys.platform == 'win32':
        flags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    try:
        proc = subprocess.run(
            [_vibe_seller_exe(), *args],
            creationflags=flags,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning(
                'vibe-seller %s exited %d: %s',
                ' '.join(args),
                proc.returncode,
                proc.stderr.strip(),
            )
        return proc.returncode
    except (OSError, subprocess.SubprocessError):
        logger.exception('Failed to run vibe-seller %s', ' '.join(args))
        return 1


def _augment_path() -> None:
    """Prepend the bundled toolchain to PATH for the daemon.

    The daemon (and its children) must find, by name:
    - ``uv`` — the workspace manager runs ``uv venv``/``uv pip`` to
      build the agent venv (bundled at the install root as uv.exe)
    - ``browser-harness`` / ``playwright`` — in the venv's Scripts dir;
      the per-store wrapper resolves the ``browser-harness`` binary there
    - ``claude`` — the agent CLI
    - ``git`` / ``bash`` / ``curl`` / ``perl`` — bundled Git for Windows
      (PortableGit). Claude Code runs its Bash tool through Git Bash on
      Windows, and the ``browser-use`` wrapper is a bash script that shells
      out to curl/perl/sleep.

    Also pins ``CLAUDE_CODE_GIT_BASH_PATH`` at the bundled bash.exe:
    Claude Code requires a file literally named ``bash.exe`` and
    otherwise silently falls back to the PowerShell tool, which can't
    run the extensionless bash wrapper. The daemon inherits os.environ,
    so setting these here is enough.
    """
    extra = [
        INSTALL_DIR / '.venv' / 'Scripts',
        INSTALL_DIR,
        INSTALL_DIR / 'claude',
        INSTALL_DIR / 'git' / 'cmd',
        INSTALL_DIR / 'git' / 'bin',
        INSTALL_DIR / 'git' / 'usr' / 'bin',
        INSTALL_DIR / 'git' / 'mingw64' / 'bin',
    ]
    dirs = [str(p) for p in extra if p.is_dir()]
    if dirs:
        os.environ['PATH'] = os.pathsep.join([
            *dirs,
            os.environ.get('PATH', ''),
        ])
        logger.info('PATH augmented with bundled tools: %s', dirs)

    # Pin Claude Code's Bash tool to the bundled Git Bash explicitly
    # (belt-and-suspenders on top of PATH) so it never falls back to
    # PowerShell on a machine that has no Git for Windows of its own.
    bash_exe = INSTALL_DIR / 'git' / 'bin' / 'bash.exe'
    if bash_exe.is_file():
        os.environ['CLAUDE_CODE_GIT_BASH_PATH'] = str(bash_exe)
        logger.info('CLAUDE_CODE_GIT_BASH_PATH=%s', bash_exe)


def _server_healthy(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _start_server() -> None:
    if _server_healthy():
        logger.info('Server already healthy on %s', URL)
        return
    logger.info('Starting server: vibe-seller start --port %d', PORT)
    _run_cli('start', '--port', str(PORT))


def _stop_server() -> None:
    logger.info('Stopping server: vibe-seller stop --port %d', PORT)
    _run_cli('stop', '--port', str(PORT))


# -- tray icon --------------------------------------------------------


def _icon_image() -> Image.Image:
    """The shared brand icon (bundled vibe-seller.ico) so the tray
    matches the web favicon; a drawn fallback if the asset is absent."""
    ico = INSTALL_DIR / 'vibe-seller.ico'
    if ico.is_file():
        try:
            return Image.open(ico)
        except OSError:
            pass
    img = Image.new('RGB', (64, 64), (99, 102, 241))
    draw = ImageDraw.Draw(img)
    draw.line(
        [(18, 16), (32, 48), (46, 16)],
        fill=(255, 255, 255),
        width=6,
        joint='curve',
    )
    return img


def _open_browser() -> None:
    """Open the UI in the default browser. os.startfile is the most
    reliable way under pythonw (no console); webbrowser as fallback."""
    try:
        if sys.platform == 'win32':
            os.startfile(URL)  # noqa: S606 — fixed localhost URL
            return
    except OSError:
        logger.warning('os.startfile failed; trying webbrowser')
    webbrowser.open(URL)


def _open_when_ready(deadline_s: float = 90.0) -> None:
    """Ensure the server is up, then open the browser. Used by the
    'Open' menu item AND the installer's --open finish action, so
    starting Vibe Seller always lands the user on a working page."""
    _start_server()
    start = time.monotonic()
    while time.monotonic() - start < deadline_s:
        if _server_healthy():
            _open_browser()
            return
        time.sleep(1.0)
    logger.warning('server not healthy after %ss; opening anyway', deadline_s)
    _open_browser()


def _on_open(icon, item):  # noqa: ARG001
    threading.Thread(target=_open_when_ready, daemon=True).start()


def _on_restart(icon, item):  # noqa: ARG001
    def _do() -> None:
        _stop_server()
        time.sleep(1.0)
        _start_server()

    threading.Thread(target=_do, daemon=True).start()


def _dialog(
    title: str,
    message: str,
    copy_rows: list[tuple[str, str]] | None = None,
    auto_copy: str | None = None,
) -> None:
    """Show a responsive dialog (per-value Copy buttons) — delegates to
    the unit-tested dialogs module, passing the localized labels."""
    dialogs.show_dialog(
        tk,
        title,
        message,
        copy_rows=copy_rows,
        auto_copy=auto_copy,
        copy_label=_t('copy'),
        ok_label=_t('ok'),
    )


def _on_check_updates(icon, item):  # noqa: ARG001
    def _do() -> None:
        res = windows_update.upgrade(silent=False)
        status = res.get('status')
        if status == 'up-to-date':
            _dialog('Vibe Seller', _t('latest', v=res.get('version')))
        elif status == 'in-progress':
            logger.info('Upgrade already in progress; ignoring click')
        elif status == 'updating':
            # "What's new": list every release being applied (not just the
            # target), so a user several versions behind sees the whole
            # delta — e.g. 0.0.8 -> 0.0.10 shows v0.0.10 AND v0.0.9. Best
            # effort: a missing changelog never blocks the update.
            msg = _t('updating', v=res.get('version'))
            try:
                notes = windows_update.fetch_release_notes(get_version())
            except Exception:  # noqa: BLE001 — changelog is cosmetic
                notes = []
            if notes:
                versions = ', '.join(f'v{n["version"]}' for n in notes)
                msg = f'{msg}\n\n{_t("updating_includes", versions=versions)}'
            notes_url = res.get('notes_url')
            copy_rows = [(_t('whats_new'), notes_url)] if notes_url else None
            _dialog('Vibe Seller', msg, copy_rows=copy_rows)
            # The installer must delete and rebuild {app}\.venv, but THIS
            # process is {app}\.venv\Scripts\pythonw.exe — staying alive
            # locks the very files it rebuilds, leaving an empty .venv and
            # the "pythonw.exe not found" failure. The installer was
            # launched detached, so stop the server and quit the tray now;
            # nothing under the install dir is left locked. This update
            # path is interactive (upgrade(silent=False)): the wizard's
            # finish page "Open Vibe Seller now" — checked by default,
            # runs the new tray with --open — brings the tray back up.
            # That does not depend on the Start at login switch.
            logger.info('Upgrade launched; stopping server and quitting tray')
            _stop_server()
            icon.stop()
        else:
            _dialog(
                _t('fail_title'),
                _t('fail', err=res.get('error'), url=res.get('manual_url')),
            )

    threading.Thread(target=_do, daemon=True).start()


def _on_lan_address(icon, item):  # noqa: ARG001
    name_url = netinfo.lan_hostname_url(PORT)
    ip_url = netinfo.lan_url(PORT)
    _dialog(
        _t('lan_title'),
        _t('lan_intro'),
        copy_rows=[('hostname', name_url), ('ip', ip_url)],
        auto_copy=name_url,  # default: copy the hostname (.local) URL
    )


# One instance for the whole tray process; constructor does no I/O.
_AUTOSTART = autostart.AutoStart(install_dir=INSTALL_DIR)


def _autostart_checked(item) -> bool:  # noqa: ARG001 — pystray passes the item
    """The menu checkmark. pystray evaluates this when BUILDING the
    menu, so a raise here would take the tray down on the next
    rebuild: degrade to unchecked (the log says why)."""
    try:
        return _AUTOSTART.is_enabled()
    except Exception:  # noqa: BLE001 — the menu must never crash the tray
        logger.exception('Start-at-login state read failed')
        return False


def _on_toggle_autostart(icon, item):  # noqa: ARG001
    def _do() -> None:
        try:
            _AUTOSTART.set_enabled(not _AUTOSTART.is_enabled())
        except Exception as exc:  # noqa: BLE001 — report, keep the tray
            logger.exception('Start-at-login toggle failed')
            _dialog(
                _t('autostart_fail_title'),
                _t('autostart_fail', err=exc),
            )
        # pystray rebuilds the menu when the callback RETURNS — that
        # rebuild already ran with the OLD state, because this work is
        # on this thread. Rebuild again now that the flag (and
        # possibly the shortcut) has changed.
        icon.update_menu()

    threading.Thread(target=_do, daemon=True).start()


def _on_quit(icon, item):  # noqa: ARG001
    _stop_server()
    icon.stop()


def main() -> int:
    # Start the server in the background, then bring up the tray.
    _augment_path()
    # Reuse the bundled interpreter for the agent venv instead of
    # letting `uv venv` download a second Python. The daemon inherits
    # this env var.
    bundled_py = INSTALL_DIR / 'python' / 'python.exe'
    if bundled_py.is_file():
        os.environ['VIBE_SELLER_BUNDLED_PYTHON'] = str(bundled_py)
    # `--open` (installer "Open now" finish step): start the server and
    # open the browser once it's healthy. NOT set by the login
    # auto-start shortcut, so reboots don't pop a browser window.
    if '--open' in sys.argv:
        threading.Thread(target=_open_when_ready, daemon=True).start()
    else:
        threading.Thread(target=_start_server, daemon=True).start()

    try:
        title = f'Vibe Seller {get_version()}'
    except Exception:  # noqa: BLE001 — tooltip is cosmetic
        title = 'Vibe Seller'
    icon = pystray.Icon(
        'vibe-seller',
        _icon_image(),
        title,
        menu=pystray.Menu(
            pystray.MenuItem(_t('open'), _on_open, default=True),
            pystray.MenuItem(_t('lan'), _on_lan_address),
            pystray.MenuItem(_t('restart'), _on_restart),
            pystray.MenuItem(_t('update'), _on_check_updates),
            pystray.MenuItem(
                _t('autostart'),
                _on_toggle_autostart,
                checked=_autostart_checked,
            ),
            pystray.MenuItem(_t('quit'), _on_quit),
        ),
    )
    logger.info('Tray starting (install_dir=%s, port=%d)', INSTALL_DIR, PORT)
    icon.run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
