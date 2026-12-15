"""A stand-in IMAP server — what an email-account test lands in.

``POST /api/email-accounts/test`` (and the poller) do a real
``imaplib.IMAP4_SSL`` login, so a fake must speak the slice of IMAP4
``imaplib`` uses on connect: a greeting, ``CAPABILITY``, ``LOGIN``,
``LOGOUT`` — over TLS from the first byte (a throwaway self-signed
certificate, generated at startup, exactly like
``tests/e2e/fake_smtp_server.py``).

One credential pair is configured at construction; a LOGIN with any
other credentials answers ``NO`` so a wrong authorization code fails
visibly — that is the difference the C4 case needs to observe. Every
login attempt is appended to the log as one JSON line.
"""

import asyncio
import json
import ssl
import threading

from tests.e2e import fake_smtp_server


class FakeImapServer:
    """One IMAP4rev1 stand-in on its own port, in-process.

    The asyncio server runs on a dedicated background thread's loop
    (an ``asyncio.run`` in ``start`` would tear the server down with
    its loop the moment ``start`` returned)."""

    def __init__(self, username: str, password: str, log_path):
        self.username = username
        self.password = password
        self.log_path = str(log_path)
        self._port = None
        self._loop = None
        self._thread = None
        # The two mail stand-ins share one throwaway-cert generator
        # (attribute access: importing the private name is flagged).
        self._ssl = fake_smtp_server._make_ssl_context()

    def start(self) -> str:
        """Listen on a free port; return ``host:port`` for clients."""
        started = threading.Event()

        def _run() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._server = self._loop.run_until_complete(
                asyncio.start_server(
                    self._handle, '127.0.0.1', 0, ssl=self._ssl
                )
            )
            self._port = self._server.sockets[0].getsockname()[1]
            started.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        started.wait(timeout=10)
        return f'127.0.0.1:{self._port}'

    def stop(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
            self._loop = None
            self._thread = None

    def _record_login(self, ok: bool) -> None:
        """Append one login attempt to the log (off the event loop)."""
        with open(self.log_path, 'a', encoding='utf-8') as fh:
            fh.write(
                json.dumps({
                    'event': 'login',
                    'ok': ok,
                    'user': self.username,
                })
                + '\n'
            )

    async def _handle(self, reader: asyncio.StreamReader, writer) -> None:
        def reply(line: str) -> None:
            writer.write(line.encode('utf-8') + b'\r\n')

        try:
            reply('* OK IMAP4rev1 fake-imap e2e stand-in ready')
            await writer.drain()
            while True:
                raw = await reader.readline()
                if not raw:
                    return
                line = raw.decode('utf-8', errors='replace').strip()
                parts = line.split(' ', 2)
                if len(parts) < 2:
                    continue
                tag, command = parts[0], parts[1].upper()
                if command == 'CAPABILITY':
                    reply('* CAPABILITY IMAP4rev1 AUTH=PLAIN')
                    reply(f'{tag} OK CAPABILITY completed')
                elif command == 'LOGIN':
                    creds = line.split(' ', 2)[2] if len(parts) > 2 else ''
                    # imaplib mixes quoting (a bare user, a quoted
                    # password): split the way the shell would.
                    import shlex  # noqa: PLC0415

                    try:
                        tokens = shlex.split(creds)
                    except ValueError:
                        tokens = creds.split()
                    ok = (
                        len(tokens) >= 2
                        and tokens[0] == self.username
                        and tokens[1] == self.password
                    )
                    await asyncio.to_thread(self._record_login, ok)
                    if ok:
                        reply(f'{tag} OK LOGIN completed')
                    else:
                        reply(f'{tag} NO [AUTHENTICATIONFAILED] Invalid')
                elif command == 'LOGOUT':
                    reply('* BYE fake-imap logging out')
                    reply(f'{tag} OK LOGOUT completed')
                    await writer.drain()
                    return
                else:
                    reply(f'{tag} OK {command} completed')
                await writer.drain()
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
            except OSError:
                pass
