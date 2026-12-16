"""IMAP ID (RFC 2971) and refused-folder handling — app.email.imap.

NetEase (163) refuses every SELECT/EXAMINE with ``Unsafe Login`` until
the client sends ``ID`` after LOGIN, and a refused folder used to read
as "0 new mails". These tests pin the fix against a NetEase-like fake
IMAP server over a REAL TCP socket, so the client's actual imaplib
framing (CAPABILITY, LOGIN, ID, EXAMINE, SEARCH, FETCH literals) is
exercised, not a mock's idea of it.
"""

import asyncio
import email.mime.text
import shlex
import threading
from unittest.mock import MagicMock

import pytest

from app.channels.email_poller import sync_account_emails
from app.email.db import search_emails
from app.email.imap import IMAPRefusedError, open_mailbox
from app.routers import email_accounts as email_accounts_route
from app.scheduler.email_sync import sync_and_record

pytestmark = pytest.mark.unit

# The text a NetEase-like server refuses folders with until the client
# sent ID (placeholders — never a real provider's support address).
UNSAFE_LOGIN = 'EXAMINE Unsafe Login. Please contact kefu@example.com for help'
USERNAME = 'someone@163.com'
PASSWORD = 'authorization-code-1'


def _one_message(subject='Hello from the test') -> bytes:
    msg = email.mime.text.MIMEText('One message body', 'plain')
    msg['Subject'] = subject
    msg['From'] = 'sender@example.com'
    msg['To'] = USERNAME
    msg['Message-ID'] = '<only-message@test.example>'
    msg['Date'] = 'Tue, 16 Dec 2026 08:00:00 +0000'
    return msg.as_bytes()


class FakeNetEaseImap:
    """A NetEase-like IMAP4rev1 stand-in on a real TCP socket.

    ``advertise_id`` lists ID in CAPABILITY and gates every
    SELECT/EXAMINE on the client having sent ID on this connection
    (exactly the 163 behaviour). ``refuse_inbox_with_id`` keeps INBOX
    refused even then — the case ID cannot fix. Without
    ``advertise_id`` the server is a plain provider: no gating, no ID
    expected. Every command line is recorded to ``commands``.
    """

    def __init__(
        self,
        message: bytes,
        *,
        advertise_id=True,
        refuse_inbox_with_id=False,
    ):
        self.message = message
        self.advertise_id = advertise_id
        self.refuse_inbox_with_id = refuse_inbox_with_id
        self.commands: list[str] = []
        self._lock = threading.Lock()
        self._port = None
        self._loop = None
        self._thread = None

    def start(self) -> int:
        """Listen on a free port; return it for clients."""
        started = threading.Event()

        def _run() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._server = self._loop.run_until_complete(
                asyncio.start_server(self._handle, '127.0.0.1', 0)
            )
            self._port = self._server.sockets[0].getsockname()[1]
            started.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        started.wait(timeout=10)
        return self._port

    def stop(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._shutdown)
            self._thread.join(timeout=5)
            self._loop = None
            self._thread = None

    def _shutdown(self) -> None:
        # Cancel connection handlers still parked on readline, so
        # stopping the loop leaves no destroyed-but-pending tasks.
        for task in asyncio.all_tasks(self._loop):
            task.cancel()
        self._server.close()
        # Let the cancellations run their finally blocks before stop.
        self._loop.call_later(0.05, self._loop.stop)

    def saw_command(self, command: str) -> bool:
        with self._lock:
            return any(c.split(' ', 2)[1] == command for c in self.commands)

    @property
    def port(self) -> int:
        assert self._port is not None, 'server not started'
        return self._port

    def _record(self, line: str) -> None:
        with self._lock:
            self.commands.append(line)

    async def _handle(self, reader: asyncio.StreamReader, writer) -> None:
        def reply(line: str) -> None:
            writer.write(line.encode('utf-8') + b'\r\n')

        id_sent = False
        selected: str | None = None
        try:
            reply('* OK IMAP4rev1 fake ready')
            await writer.drain()
            while True:
                raw = await reader.readline()
                if not raw:
                    return
                line = raw.decode('utf-8', errors='replace').strip()
                self._record(line)
                parts = line.split(' ', 2)
                if len(parts) < 2:
                    continue
                tag, command = parts[0], parts[1].upper()
                rest = parts[2] if len(parts) > 2 else ''

                if command == 'CAPABILITY':
                    caps = 'IMAP4rev1'
                    if self.advertise_id:
                        caps += ' ID'
                    reply(f'* CAPABILITY {caps}')
                    reply(f'{tag} OK CAPABILITY completed')
                elif command == 'LOGIN':
                    try:
                        user, password = shlex.split(rest)
                    except ValueError:
                        user, password = '', ''
                    if user == USERNAME and password == PASSWORD:
                        reply(f'{tag} OK LOGIN completed')
                    else:
                        reply(
                            f'{tag} NO [AUTHENTICATIONFAILED] '
                            'invalid authorization code'
                        )
                elif command == 'ID':
                    id_sent = True
                    reply('* ID ("name" "fake" "version" "1.0")')
                    reply(f'{tag} OK ID completed')
                elif command == 'LIST':
                    reply('* LIST (\\HasNoChildren) "/" "INBOX"')
                    reply('* LIST (\\HasNoChildren \\Sent) "/" "Sent"')
                    reply(f'{tag} OK LIST completed')
                elif command in ('SELECT', 'EXAMINE'):
                    folder = rest.strip().strip('"')
                    refused = self.advertise_id and not id_sent
                    refused = refused or (
                        self.refuse_inbox_with_id and folder == 'INBOX'
                    )
                    if refused:
                        reply(
                            f'{tag} NO {command} Unsafe Login. Please '
                            'contact kefu@example.com for help'
                        )
                    elif folder in ('INBOX', 'Sent'):
                        selected = folder
                        count = 1 if folder == 'INBOX' else 0
                        reply(f'* {count} EXISTS')
                        reply('* 0 RECENT')
                        reply(f'{tag} OK [READ-ONLY] {command} completed')
                    else:
                        reply(f'{tag} NO no such mailbox')
                elif command == 'SEARCH':
                    if selected == 'INBOX':
                        reply('* SEARCH 1')
                    else:
                        reply('* SEARCH')
                    reply(f'{tag} OK SEARCH completed')
                elif command == 'FETCH':
                    if selected != 'INBOX':
                        reply(f'{tag} OK FETCH completed')
                        await writer.drain()
                        continue
                    # One message: a literal exactly len(message) bytes
                    # long, framed the way imaplib parses.
                    reply(
                        f'* 1 FETCH (FLAGS (\\Seen) RFC822 '
                        f'{{{len(self.message)}}}'
                    )
                    await writer.drain()
                    writer.write(self.message)
                    writer.write(b')\r\n')
                    reply(f'{tag} OK FETCH completed')
                elif command == 'LOGOUT':
                    reply('* BYE fake logging out')
                    reply(f'{tag} OK LOGOUT completed')
                    await writer.drain()
                    return
                else:
                    reply(f'{tag} OK {command} completed')
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            try:
                writer.close()
            except OSError:
                pass


@pytest.fixture(autouse=True)
def _use_tmp_email_dir(tmp_path, monkeypatch):
    """Redirect per-account email DBs and attachments to tmp."""
    monkeypatch.setattr('app.email.db.EMAIL_DBS_DIR', tmp_path)
    monkeypatch.setattr(
        'app.channels.email_poller.attachments_dir_for_account',
        lambda aid: tmp_path / f'{aid}_att',
    )


def _account(port) -> MagicMock:
    acct = MagicMock()
    acct.id = 'acct-netease'
    acct.email = USERNAME
    acct.imap_host = '127.0.0.1'
    acct.imap_port = port
    acct.use_ssl = False
    return acct


class TestSyncSendsID:
    @pytest.mark.asyncio
    async def test_id_sent_and_inbox_stored(self):
        """(a) the sync sends ID and stores the INBOX mail."""
        server = FakeNetEaseImap(_one_message())
        port = server.start()
        try:
            count = await sync_account_emails(_account(port), PASSWORD)
        finally:
            server.stop()

        assert count == 1
        assert server.saw_command('ID')
        results = search_emails(
            'acct-netease',
            since='2020-01-01T00:00:00',
            keywords=['Hello'],
        )
        assert len(results) == 1
        assert results[0]['subject'] == 'Hello from the test'

    @pytest.mark.asyncio
    async def test_provider_without_id_syncs_and_sends_no_id(self):
        """(d) a server without the ID capability gets no ID command."""
        server = FakeNetEaseImap(_one_message(), advertise_id=False)
        port = server.start()
        try:
            count = await sync_account_emails(_account(port), PASSWORD)
        finally:
            server.stop()

        assert count == 1
        assert not server.saw_command('ID')
        results = search_emails(
            'acct-netease',
            since='2020-01-01T00:00:00',
            keywords=['Hello'],
        )
        assert len(results) == 1


class TestRefusedInboxIsAnError:
    @pytest.mark.asyncio
    async def test_refused_inbox_raises_with_server_text(self):
        """(b) a refused INBOX raises; the message carries the text."""
        server = FakeNetEaseImap(_one_message(), refuse_inbox_with_id=True)
        port = server.start()
        try:
            with pytest.raises(IMAPRefusedError, match='Unsafe Login'):
                await sync_account_emails(_account(port), PASSWORD)
        finally:
            server.stop()

    @pytest.mark.asyncio
    async def test_sync_and_record_stores_the_refusal(self, monkeypatch):
        """(b) the refusal lands in sync_error via sync_and_record."""

        class _RecordingSession:
            def __init__(self):
                self.updates = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, stmt):
                self.updates.append(stmt)

            async def commit(self):
                pass

        fake = _RecordingSession()
        monkeypatch.setattr(
            'app.scheduler.email_sync.async_session', lambda: fake
        )
        monkeypatch.setattr(
            'app.scheduler.email_sync.decrypt_password',
            lambda encrypted: PASSWORD,
        )
        monkeypatch.setattr(
            'app.scheduler.email_sync.init_email_db', lambda account_id: None
        )

        async def _refused(account, password):
            raise IMAPRefusedError(
                f'the server refused to open INBOX: {UNSAFE_LOGIN}'
            )

        monkeypatch.setattr(
            'app.scheduler.email_sync.sync_account_emails', _refused
        )
        account = MagicMock()
        account.id = 'acct-refused'
        with pytest.raises(IMAPRefusedError, match='Unsafe Login'):
            await sync_and_record(account)

        (stmt,) = fake.updates
        params = stmt.compile().params
        assert 'Unsafe Login' in params['sync_error']


class TestBindingTest:
    async def _test(self, server, password=PASSWORD) -> dict:
        request = email_accounts_route._TestConnectionRequest(
            email=USERNAME,
            imap_host='127.0.0.1',
            imap_port=server.port,
            password=password,
            use_ssl=False,
        )
        return await email_accounts_route.test_connection(
            request, _user=MagicMock()
        )

    @pytest.mark.asyncio
    async def test_passes_when_id_unlocks_the_mailbox(self):
        server = FakeNetEaseImap(_one_message())
        server.start()
        try:
            result = await self._test(server)
        finally:
            server.stop()
        assert result == {
            'ok': True,
            'message': 'Connection successful',
        }

    @pytest.mark.asyncio
    async def test_reports_the_servers_text(self):
        """(c) a still-refused INBOX is ok: False with the text.

        The exact string is pinned: it is what the Settings UI shows,
        and it must carry the server's reason exactly once.
        """
        server = FakeNetEaseImap(_one_message(), refuse_inbox_with_id=True)
        server.start()
        try:
            result = await self._test(server)
        finally:
            server.stop()
        assert result == {
            'ok': False,
            'message': 'The server refused to open INBOX: '
            'EXAMINE Unsafe Login. Please contact kefu@example.com '
            'for help',
        }

    @pytest.mark.asyncio
    async def test_reports_login_failure_text(self):
        server = FakeNetEaseImap(_one_message())
        server.start()
        try:
            result = await self._test(server, password='wrong-code')
        finally:
            server.stop()
        assert result['ok'] is False
        assert 'invalid authorization code' in result['message']


class TestOpenMailboxSendsID:
    def test_id_sent_through_the_opener(self):
        """The opener itself sends ID on an advertising server."""
        server = FakeNetEaseImap(_one_message())
        port = server.start()
        try:
            mail = open_mailbox(
                '127.0.0.1', port, USERNAME, PASSWORD, use_ssl=False
            )
            try:
                status, _ = mail.select('INBOX', readonly=True)
                assert status == 'OK'
            finally:
                mail.logout()
        finally:
            server.stop()
        assert server.saw_command('ID')

    def test_no_id_without_capability(self):
        server = FakeNetEaseImap(_one_message(), advertise_id=False)
        port = server.start()
        try:
            mail = open_mailbox(
                '127.0.0.1', port, USERNAME, PASSWORD, use_ssl=False
            )
            try:
                mail.select('INBOX', readonly=True)
            finally:
                mail.logout()
        finally:
            server.stop()
        assert not server.saw_command('ID')
