"""Stand-in workplace CLIs (gws / wecom-cli / lark-cli / dws) for e2e.

Installed through the real integration path from ``fake_cli_upstream``
and named after the binary it stands in for (``argv[0]``); what it
speaks is the slice of each CLI's contract the product's parsers and
the e2e asserts read (the same stub shape as
``tests/fixtures/fake_workplace_cli.py``):

* gws — ``--version``; ``auth status`` (JSON, key file and keyring
  backend from this server's env); ``auth login -s ...`` prints a
  Google sign-in link whose ``redirect_uri`` is a localhost port it
  listens on; a refusal (no ``code=``) drops the connection unanswered
  and exits non-zero.
* wecom-cli — ``--version``; ``auth show`` (unauthorized);
  ``auth init --noninteractive --no-browser --output-qrcode qr.png``
  prints a work.weixin.qq.com scan URL, writes the QR PNG, waits.
* lark-cli — ``--version``; ``auth status`` (exit 3, not_configured);
  ``config init --new`` prints an open.feishu.cn link and waits;
  ``auth login --recommend --json`` prints a device-authorization
  event and waits.
* dws — ``--version``; ``auth status --format json --readonly`` (JSON,
  not authenticated); ``auth login --device ...`` prints a code line
  and a login URL, then waits.

Nothing is ever approved: a login waits until the product cancels it
(the process is killed). No real account or network is involved.
"""

import json
import os
from pathlib import Path
import socket
import sys
import time

# The upstream module replaces this line with the release's version.
VERSION = '__VERSION__'

BINARY = Path(sys.argv[0]).name
ARGS = sys.argv[1:]

PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
    b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8'
    b'\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
)


def say(text: str) -> None:
    print(text, flush=True)


def wait_forever() -> None:
    """Block until the product cancels the login (kills this process)."""
    while True:
        time.sleep(1)


def gws(args: list[str]) -> int:
    if args[:2] == ['auth', 'status']:
        config = Path(os.environ.get('GOOGLE_WORKSPACE_CLI_CONFIG_DIR') or '.')
        key = config / 'client_secret.json'
        exists = key.is_file()
        data = {
            'auth_method': 'none',
            'client_config_exists': exists,
            'encrypted_credentials_exists': False,
            'plain_credentials_exists': False,
            'keyring_backend': os.environ.get(
                'GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND', 'file'
            ),
        }
        if exists:
            data['client_config'] = str(key)
            try:
                installed = json.loads(key.read_text(encoding='utf-8'))[
                    'installed'
                ]
                data['project_id'] = installed['project_id']
            except (OSError, ValueError, KeyError, TypeError):
                pass
        say(json.dumps(data, indent=2))
        return 0
    if args[:2] == ['auth', 'login']:
        return _gws_login()
    if args[:2] == ['auth', 'logout']:
        return 0
    return 2


def _gws_login() -> int:
    config = Path(os.environ.get('GOOGLE_WORKSPACE_CLI_CONFIG_DIR') or '.')
    client_id = 'e2e-placeholder.apps.googleusercontent.com'
    try:
        installed = json.loads(
            (config / 'client_secret.json').read_text(encoding='utf-8')
        )
        client_id = installed['installed']['client_id']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    srv = socket.socket()
    srv.bind(('127.0.0.1', 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    say('Open this URL in your browser to authenticate:')
    say(
        '  https://accounts.google.com/o/oauth2/auth'
        '?scope=https://www.googleapis.com/auth/drive'
        '&access_type=offline'
        f'&redirect_uri=http://localhost:{port}'
        '&response_type=code'
        f'&client_id={client_id}'
        '&prompt=select_account+consent'
    )
    srv.settimeout(900)
    while True:
        try:
            conn, _ = srv.accept()
        except TimeoutError:
            say('error[auth]: OAuth flow failed: timed out')
            return 4
        request = conn.makefile('rb').readline().decode('utf-8', 'replace')
        if 'code=' in request:
            conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok')
            conn.close()
            say('logged in')
            return 0
        # Like gws's proxy-aware flow on a refusal: no answer, exit.
        conn.close()
        say('error[auth]: OAuth flow failed: access_denied')
        return 2


def wecom(args: list[str]) -> int:
    if args[:2] == ['auth', 'show']:
        say('Status: unauthorized')
        return 0
    if args[:2] == ['auth', 'init']:
        say('https://work.weixin.qq.com/wework_admin/login_wx?e2e=1')
        qr = Path('qr.png')
        if '--output-qrcode' in args:
            index = args.index('--output-qrcode')
            if index + 1 < len(args):
                qr = Path(args[index + 1])
        qr.parent.mkdir(parents=True, exist_ok=True)
        qr.write_bytes(PNG)
        say(f'二维码已保存到 {qr}')
        wait_forever()
    return 2


def lark(args: list[str]) -> int:
    if args[:2] == ['auth', 'status']:
        print('not_configured', file=sys.stderr, flush=True)
        return 3
    if args[:2] == ['auth', 'login']:
        say(
            json.dumps({
                'event': 'device_authorization',
                'verification_uri_complete': (
                    'https://open.feishu.cn/device-e2e?e2e=1'
                ),
                'user_code': 'E2E-0000',
            })
        )
        wait_forever()
    if args[:2] == ['config', 'init']:
        say('https://open.feishu.cn/app-e2e/config')
        wait_forever()
    return 2


def dws(args: list[str]) -> int:
    if args[:2] == ['auth', 'status']:
        say(json.dumps({'authenticated': False}))
        return 0
    if args[:2] == ['auth', 'login']:
        say('授权码：E2E-0000')
        say('https://login.dingtalk.com/oauth2/device/verify?userCode=E2E-0000')
        wait_forever()
    return 2


def main() -> int:
    if ARGS[:1] in (['--version'], ['-V']):
        say(f'{BINARY} {VERSION} (e2e stand-in)')
        return 0
    if BINARY == 'gws':
        return gws(ARGS)
    if BINARY == 'wecom-cli':
        return wecom(ARGS)
    if BINARY == 'lark-cli':
        return lark(ARGS)
    if BINARY == 'dws':
        return dws(ARGS)
    print(f'unknown binary: {BINARY}', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
