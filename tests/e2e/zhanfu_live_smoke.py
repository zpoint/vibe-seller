"""Live smoke test for the 站斧 (Zhanfu) bind / open / close flow.

Runs against the REAL Zhanfu client on Windows, WSL (driving the
Windows side over 127.0.0.1) or macOS. NOT a CI test: it pins the
coupling to the vendor's local API shapes (verified live 2026-12-10,
client 5.3.19, on Windows). If Zhanfu changes its API (the Http.ini
port record, the data-null logged-out shape, the WebDriverPort
field), a scenario FAILS and names what broke.

It reads `test.yaml` from the repo root (gitignored — local-only
config) and SKIPS cleanly when the file or the client is absent:

    python tests/e2e/zhanfu_live_smoke.py
    python tests/e2e/zhanfu_live_smoke.py --restart  # kill client
                                                    # + relaunch

Scenarios: Http.ini discovery, list (the logged-in account's stores),
open → WebDriverPort → CDP /json/version (Chromium), open-again →
same port (attach), env_was_open (the kernel process check), close →
the kernel process is gone, and with --restart: client killed →
ensure_running relaunches it. The login round trip stays in the unit
suite (it would switch the machine's account); this smoke only
verifies the logged-in path.

Exit 0 ⇒ all passed; 1 ⇒ one failed.
"""

import argparse
import asyncio
from pathlib import Path
import sys

import aiohttp
import yaml

from app.browser.adapters.zhanfu import ZhanfuClient
from app.browser.inject.errors import ClientNotRunning, LoginRequired
from app.browser.ziniao_utils import get_platform

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TEST_YAML = _REPO_ROOT / 'test.yaml'

_results: list[tuple[str, bool, str]] = []


def _record(name: str, passed: bool, detail: str = '') -> None:
    _results.append((name, passed, detail))
    mark = 'PASS' if passed else 'FAIL'
    print(f'  [{mark}] {name}' + (f' — {detail}' if detail else ''), flush=True)


def _load_config() -> dict | None:
    """The zhanfu block of test.yaml, or None (skip cleanly)."""
    if not _TEST_YAML.is_file():
        return None
    try:
        data = yaml.safe_load(_TEST_YAML.read_text(encoding='utf-8'))
    except yaml.YAMLError:
        return None
    cfg = (data or {}).get('zhanfu') or {}
    if not cfg.get('username'):
        return None
    return cfg


def _kill_client() -> None:
    """Kill the ZhanFu client processes (by install path; the kernels
    under %LOCALAPPDATA%\\zhanfubrowser are never touched)."""
    if get_platform() == 'mac':
        import subprocess

        subprocess.run(
            ['pkill', '-f', 'ZhanFu.app'],
            check=False,
        )
        return
    from app.browser.win_app_registry import run_powershell

    run_powershell(
        '$p = Get-CimInstance Win32_Process | Where-Object { '
        "$_.ExecutablePath -like 'C:\\Users\\*\\AppData\\Local\\Programs"
        "\\ZhanFu\\*' }; "
        '$p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force '
        '-ErrorAction SilentlyContinue }; '
        '"killed=" + $p.Count',
        timeout=30.0,
    )


async def _cdp_is_chromium(host: str, port: int) -> str:
    """The /json/version Browser string ('' when unreachable)."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f'http://{host}:{port}/json/version',
                timeout=aiohttp.ClientTimeout(total=5),
            ) as r:
                body = await r.json(content_type=None)
                return str(body.get('Browser') or '')
    except Exception:
        return ''


async def main(restart: bool) -> int:
    cfg = _load_config()
    if cfg is None:
        print('SKIP: no zhanfu section in test.yaml (or no test.yaml)')
        return 0
    creds = {
        'zhanfu_username': str(cfg.get('username') or ''),
        'zhanfu_password': str(cfg.get('password') or ''),
    }

    print('platform:', get_platform())

    # ── discovery + ensure_running ─────────────────────────────────
    client = ZhanfuClient(dict(creds))
    port = await client.discover_port()
    _record(
        'discovery: Http.ini port answers the action echo',
        port is not None,
        f'port={port}',
    )
    if port is None:
        _record(
            'ensure_running launches/attaches the client',
            False,
            'no port discovered; cannot continue',
        )
        return 1
    try:
        await client.ensure_running()
        _record('ensure_running', True, f'port={client._port}')
    except (ClientNotRunning, LoginRequired) as e:
        _record('ensure_running', False, str(e)[:120])
        return 1

    # ── logged in + list ───────────────────────────────────────────
    try:
        await client.ensure_logged_in()
        _record('ensure_logged_in (the account is signed in)', True)
    except LoginRequired as e:
        _record(
            'ensure_logged_in (the account is signed in)', False, str(e)[:120]
        )
        return 1
    stores = await client.list_stores()
    _record(
        'list: the account sees its stores',
        True,
        f'{len(stores)} store(s)',
    )
    if not stores:
        print(
            '  (no store authorized to this account — the open '
            'scenarios need one)'
        )
        return 0 if all(ok for _, ok, _ in _results) else 1
    ref = stores[0].open_ref

    # ── open → webdriver port → CDP ────────────────────────────────
    opened = await client.open_store(ref)
    browser = await _cdp_is_chromium(opened.cdp_host, opened.cdp_port)
    _record(
        'open: WebDriverPort serves a Chromium CDP endpoint',
        browser.startswith('Chrome/'),
        f'{opened.cdp_port} {browser}',
    )
    await client.after_open(opened)

    # ── attach: open again → same port ─────────────────────────────
    opened2 = await client.open_store(ref)
    _record(
        'open again attaches (same WebDriverPort)',
        opened2.cdp_port == opened.cdp_port,
        f'{opened.cdp_port} -> {opened2.cdp_port}',
    )

    # ── env_was_open (the process truth) ───────────────────────────
    was_open = await client.env_was_open(ref)
    _record('env_was_open: the kernel process is live', was_open is True)

    # ── close → the kernel process is gone ─────────────────────────
    await client.close_store(ref)
    gone = await client.env_was_open(ref)
    _record('close: the kernel process is gone', gone is False)

    # ── the restart round (only with --restart) ────────────────────
    if restart:
        _kill_client()
        await asyncio.sleep(3)
        fresh = ZhanfuClient(dict(creds))
        try:
            await fresh.ensure_running()
            await fresh.ensure_logged_in()
            _record(
                'restart: killed client relaunches + stays signed in',
                True,
                f'port={fresh._port}',
            )
        except (ClientNotRunning, LoginRequired) as e:
            _record(
                'restart: killed client relaunches + stays signed in',
                False,
                str(e)[:120],
            )

    ok = all(passed for _, passed, _ in _results)
    print('RESULT:', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--restart',
        action='store_true',
        help='also kill the client and verify the relaunch',
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.restart)))
