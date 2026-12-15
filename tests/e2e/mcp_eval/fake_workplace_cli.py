#!/usr/bin/env python3
"""A stand-in wecom-cli whose QR login the harness can complete.

Served by the eval's local npm registry (``fake_npm_registry.py``) and
installed by the REAL install path — so the agent-driven flow
(integration install → login → enable) runs against this binary, not
the vendor's. What it speaks:

* ``--version`` — the fake's version.
* ``auth init --noninteractive --no-browser --output-qrcode qr.png`` —
  print the login URL (the line the server's login parser looks for)
  and save a QR PNG, then WAIT until the harness drops
  ``scan.done`` into the CLI's state dir (the person scanning). The
  scan writes ``credentials.enc`` — the signed-in marker the app's
  own ``auth show`` reads — and the process exits 0, which the login
  session reads as success.
* ``auth show`` — authorized exactly when ``credentials.enc`` exists.
* ``mail`` — WeCom's JSON; errcode 850003 when ``standin.json`` holds
  ``{"expired": true}`` (the expiry shape the app probes for).

State dir from ``WECOM_CLI_CONFIG_DIR`` — the app's runner always
sets it (``WeCom.env``); a default beside this file covers direct
runs. No real account, no network.
"""

import json
import os
from pathlib import Path
import sys
import time

VERSION = '1.3.4-e2e'

STATE = Path(os.environ.get('WECOM_CLI_CONFIG_DIR') or '.')


def _qr_png() -> bytes:
    """A tiny solid PNG — anything non-empty reads as a saved QR."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        crc = struct.pack('>I', zlib.crc32(body) & 0xFFFFFFFF)
        return struct.pack('>I', len(data)) + body + crc

    row = b'\x00' + bytes((30, 90, 200)) * 64
    ihdr = struct.pack('>IIBBBBB', 64, 64, 8, 2, 0, 0, 0)
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', ihdr)
        + chunk(b'IDAT', zlib.compress(row * 64))
        + chunk(b'IEND', b'')
    )


def _expired() -> bool:
    try:
        return bool(
            json.loads(
                (STATE / 'standin.json').read_text(encoding='utf-8')
            ).get('expired')
        )
    except (OSError, ValueError):
        return False


def cmd_version() -> int:
    print(f'wecom-cli {VERSION} (e2e stand-in)')
    return 0


def cmd_auth(args: list[str]) -> int:
    if args[:1] == ['show']:
        signed_in = (STATE / 'credentials.enc').exists()
        print(
            'Status: authorized\nBot ID: aibEXAMPLE'
            if signed_in
            else 'Status: unauthorized'
        )
        return 0
    if args[:2] == ['init']:
        # The URL line and the saved-QR line are exactly what
        # wecom.py's login parser looks for.
        marker = f'e2e-{os.getpid()}-{int(time.time())}'
        print(
            'https://work.weixin.qq.com/wework_admin/login_wx?'
            f'wecom-login-e2e&key={marker}'
        )
        qr_path = Path('qr.png')
        for index, arg in enumerate(args):
            if arg == '--output-qrcode' and index + 1 < len(args):
                qr_path = Path(args[index + 1])
        qr_path.write_bytes(_qr_png())
        print(f'二维码已保存到 {qr_path}')
        # The person scans: the harness drops scan.done (the simulated
        # user's reply). 330 s is the login step's own budget.
        deadline = time.time() + 320
        STATE.mkdir(parents=True, exist_ok=True)
        while time.time() < deadline:
            if (STATE / 'scan.done').exists():
                (STATE / 'credentials.enc').write_text(
                    'e2e stand-in', encoding='utf-8'
                )
                print('登录成功')
                return 0
            time.sleep(0.5)
        print('{"error": {"message": "login timed out"}}')
        return 1
    print('{"error": {"message": "unsupported auth command"}}')
    return 1


def cmd_mail() -> int:
    if _expired():
        print('{"errcode": 850003, "errmsg": "user authorization has expired"}')
        return 0
    print('{"errcode": 0, "errmsg": "ok"}')
    return 0


def main(argv: list[str]) -> int:
    with (STATE / 'calls.log').open('a', encoding='utf-8') as log:
        log.write(json.dumps(argv) + '\n')
    if argv[:1] == ['--version']:
        return cmd_version()
    if argv[:1] == ['auth']:
        return cmd_auth(argv[1:])
    if argv[:1] == ['mail']:
        return cmd_mail()
    # Anything else: a benign ok, like a CLI with nothing to report.
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
