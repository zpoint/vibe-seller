"""The one place an IMAP session is opened.

``app.email.sender`` is the one function that opens SMTP; this module
is its IMAP twin. The poller and the binding test both connect through
:func:`open_mailbox`, so every session does the same LOGIN + ``ID``
handshake: NetEase (163) refuses every SELECT/EXAMINE with
``Unsafe Login`` until the client sends ``ID`` (RFC 2971) after LOGIN,
while providers that do not advertise ``ID`` get no ID command at all.

A mailbox whose INBOX the server refuses is an error the caller sees —
never a silent ``0 new mails``: :class:`IMAPRefusedError` (an
``imaplib.IMAP4.error`` subclass) carries the server's own text, so it
reaches the sync record (``sync_error``), the agent and the log.
"""

import imaplib
import logging

from app.version import get_version

logger = logging.getLogger(__name__)

# imaplib only runs commands registered in its table, and has no
# wrapper for the ID extension. RFC 2971 allows ID in every state;
# we only ever send it after LOGIN (AUTH).
imaplib.Commands['ID'] = ('NONAUTH', 'AUTH', 'SELECTED', 'LOGOUT')


class IMAPRefusedError(imaplib.IMAP4.error):
    """The server refused a folder operation; message = its own text."""


def open_mailbox(
    host: str,
    port: int,
    email: str,
    password: str,
    *,
    use_ssl: bool = True,
) -> imaplib.IMAP4_SSL | imaplib.IMAP4:
    """Connect (SSL or not), LOGIN, then identify via ``ID`` once.

    The ID is sent only when the server advertises it (checked on the
    CAPABILITY list imaplib reads at connect). A failed ID logs a
    warning and never fails the session — a provider that rejects the
    command still syncs.
    """
    if use_ssl:
        mail = imaplib.IMAP4_SSL(host, port)
    else:
        mail = imaplib.IMAP4(host, port)
    try:
        mail.login(email, password)
    except Exception:
        # A half-open session (connected, not logged in) is closed
        # before the failure surfaces.
        try:
            mail.logout()
        except Exception:
            pass
        raise
    _identify(mail)
    return mail


def _identify(mail: imaplib.IMAP4_SSL | imaplib.IMAP4) -> None:
    """Send RFC 2971 ``ID`` so NetEase allows folder access."""
    if 'ID' not in (mail.capabilities or ()):
        return
    version = get_version()
    try:
        mail.xatom(
            'ID',
            f'("name" "vibe-seller" "version" "{version}" '
            '"vendor" "vibe-seller")',
        )
    except imaplib.IMAP4.error as exc:
        logger.warning('IMAP ID command failed: %s', exc)


def response_detail(data) -> str:
    """The text of an imaplib response (``[b'...']`` → ``'...'``)."""
    if not data:
        return ''
    return ' '.join(
        part.decode('utf-8', errors='replace')
        if isinstance(part, bytes)
        else str(part)
        for part in data
        if part
    )


def select_readonly(
    mail: imaplib.IMAP4_SSL | imaplib.IMAP4, folder: str
) -> None:
    """EXAMINE *folder*, raising :class:`IMAPRefusedError` on refusal.

    The error message carries the server's own text (``EXAMINE Unsafe
    Login. ...``), so a caller that surfaces it shows the server's
    reason instead of a generic failure.
    """
    try:
        status, data = mail.select(folder, readonly=True)
    except imaplib.IMAP4.error as exc:
        raise IMAPRefusedError(
            f'the server refused to open {folder}: {exc}'
        ) from exc
    if status != 'OK':
        detail = response_detail(data) or status
        raise IMAPRefusedError(f'the server refused to open {folder}: {detail}')
