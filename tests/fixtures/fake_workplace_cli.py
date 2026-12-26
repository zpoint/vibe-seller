"""A stand-in workplace CLI for the ``app.cli_integrations`` tests.

Behaves like the real ones in the ways the framework depends on, with
its state in ``$FAKE_CLI_STATE`` (a directory):

    --version                     prints a version, exit 0
    auth status                   JSON {configured, logged_in, user}
    config init                   prints a setup URL, blocks until approved
    auth login [--qr <png>]       prints a device URL + code (or writes a
                                  QR PNG), blocks until approved; then
                                  exits $FAKE_CLI_LOGIN_EXIT (0), after a
                                  very long JSON line if
                                  $FAKE_CLI_LONG_LINE is set
    auth login --listen           like gws: prints a sign-in link whose
                                  redirect_uri is a localhost port it
                                  listens on; the one request it gets
                                  signs in (``code=``) or refuses
                                  (closing it unanswered, as gws's
                                  proxy flow does; with
                                  $FAKE_CLI_REFUSAL=wait it answers 400
                                  and keeps waiting, as its default
                                  flow does)

Every run, like ``dws``, unpacks a runtime file (``RUNTIME``) next to
the executable — what Windows then holds open while it scans it.

"Approving" is a file the test drops: ``approve`` (consumed by each
step) or ``deny`` (the CLI exits 3, like a user who said no).
"""

import json
import os
from pathlib import Path
import sys
import time

PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
    b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8'
    b'\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
)

RUNTIME = '.fake-runtime.lock'  # = fake_cli_integration.RUNTIME

state = Path(os.environ['FAKE_CLI_STATE'])
state.mkdir(parents=True, exist_ok=True)
args = sys.argv[1:]
Path(sys.argv[0]).with_name(RUNTIME).touch()


def say(text: str) -> None:
    sys.stdout.write(text + '\n')
    sys.stdout.flush()


def publish_pid() -> None:
    """Write ``login-pid`` whole: a test reads it once it exists."""
    part = state / 'login-pid.part'
    part.write_text(str(os.getpid()), encoding='utf-8')
    part.replace(state / 'login-pid')


def wait_for_approval() -> None:
    deadline = time.time() + float(os.environ.get('FAKE_CLI_WAIT_S', '30'))
    while time.time() < deadline:
        if (state / 'deny').exists():
            say('authorization denied by the user')
            sys.exit(3)
        approve = state / 'approve'
        if approve.exists():
            approve.unlink()
            return
        time.sleep(0.05)
    say('authorization expired')
    sys.exit(4)


if args == ['--version']:
    say(f'fakecli {os.environ.get("FAKE_CLI_VERSION", "1.2.3")}')
    sys.exit(0)

if args[:2] == ['auth', 'status']:
    token = state / 'token'
    say(
        json.dumps({
            'configured': (state / 'config').exists(),
            'logged_in': token.exists(),
            'user': token.read_text(encoding='utf-8')
            if token.exists()
            else None,
        })
    )
    sys.exit(0)

if args[:2] == ['config', 'init']:
    say('Open https://fake.example/setup?app=APP1 to create the app')
    wait_for_approval()
    (state / 'config').write_text('app', encoding='utf-8')
    say('configured')
    sys.exit(0)

if args[:3] == ['auth', 'login', '--listen']:
    import socket

    srv = socket.socket()
    srv.bind(('127.0.0.1', 0))
    srv.listen(1)
    srv.settimeout(float(os.environ.get('FAKE_CLI_WAIT_S', '30')))
    port = srv.getsockname()[1]
    publish_pid()
    say('Open this URL in your browser to authenticate:')
    say(
        '  https://accounts.fake.example/o/auth?scope=a%20b&'
        f'redirect_uri=http://localhost:{port}&response_type=code'
    )
    while True:
        try:
            conn, _ = srv.accept()
        except TimeoutError:
            say('authorization expired')
            sys.exit(4)
        request = conn.makefile('rb').readline().decode()
        (state / 'callback').write_text(request.split(' ')[1], encoding='utf-8')
        if 'code=' in request:
            break
        if os.environ.get('FAKE_CLI_REFUSAL') == 'wait':
            # gws's default (yup-oauth2) flow: "no code", and it keeps
            # waiting for a redirect that never comes.
            conn.sendall(b'HTTP/1.1 400 Bad Request\r\n\r\nNo code in URL')
            conn.close()
            continue
        # gws's proxy-aware flow: no code -> error, no answer at all.
        conn.close()
        say('error[auth]: OAuth flow failed: access_denied')
        sys.exit(2)
    conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok')
    conn.close()
    (state / 'token').write_text(
        os.environ.get('FAKE_CLI_USER', 'Alice'), encoding='utf-8'
    )
    say('logged in')
    sys.exit(0)

if args[:2] == ['auth', 'login']:
    if '--qr' in args:
        Path(args[args.index('--qr') + 1]).write_bytes(PNG)
        say('scan the QR code with the app')
    else:
        say('Visit https://fake.example/device and enter code WXYZ-1234')
    publish_pid()
    wait_for_approval()
    (state / 'token').write_text(
        os.environ.get('FAKE_CLI_USER', 'Alice'), encoding='utf-8'
    )
    # Like lark-cli when the org admin withheld scopes: signed in, one
    # long JSON line listing every scope, and a non-zero exit.
    if os.environ.get('FAKE_CLI_LONG_LINE'):
        granted = [f'scope{i}:read' for i in range(20000)]
        say(json.dumps({'event': 'authorization_complete', 'granted': granted}))
    say('logged in')
    sys.exit(int(os.environ.get('FAKE_CLI_LOGIN_EXIT', '0')))

sys.stderr.write(f'unknown command: {args}\n')
sys.exit(2)
