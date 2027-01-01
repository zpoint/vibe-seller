"""站斧 auto-login: stored account + password, driven through the
client's own official ``Login`` ACTION — the R2 improvement over
BitBrowser's inspector-driven form: no DOM, no inspector lock, the
local API IS the login surface.

The design mirrors the BitBrowser vendor's login module (the
user's binding direction) with what 站斧's API supports:

- The account + password are stored through the GENERIC credentials
  route (Fernet-encrypted, masked) and injected into the browser
  config as ``zhanfu_username`` / ``zhanfu_password``.
- ``ensure_logged_in`` (the ONLY place auto-login happens) makes ONE
  Login attempt per flow — plus the single ``isboss`` flip below.
- The ``isboss`` flag (老板 vs 员工): a member login needs
  ``isboss=false``, a boss account ``true``. A WRONG flag answers the
  same 「用户名或密码错误」 as a wrong password (recorded live) but
  WITHOUT the wrong-password lockout counter (「还有N次将锁定」 was
  absent), so one flip is safe. Whichever flag worked is PERSISTED
  here and reused, so only the first flow can ever pay the flip.
  Five consecutive wrong passwords lock the account for a while —
  never retry a failed login inside one flow.
- The refusal state persists per machine in a small vendor-owned JSON
  file under ``VIBE_HOME/vendors/zhanfu/login-state.json``: our last
  auto-login followed by another logged-out state within 15 minutes
  means another device is using the account (站斧, like BitBrowser,
  keeps one login per account per machine) — REFUSE with the
  kick-shaped hint instead of ping-ponging two machines. A successful
  sign-in (ours or the user's) lifts the refusal.
- The official doc's warning 「登录会关闭店铺」 (Login closes every
  open store) is harmless here: Login is only ever called when the
  client is logged out, when nothing works anyway.
- The password rides ONE ``Login`` request body and nowhere else; the
  shared response path never logs payloads (R4).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import time

logger = logging.getLogger(__name__)

# ``BrowserVendorSpec.login_notes``: what a store task is told.
LOGIN_NOTES = (
    'the user saves the account and password in the Zhanfu client, in '
    'the settings of this store. It hosts passkeys for Amazon and '
    'Microsoft pages only.'
)

# The policy file lives under VIBE_HOME, vendor-owned.
_POLICY_DIR = Path('vendors') / 'zhanfu'
_POLICY_FILE = _POLICY_DIR / 'login-state.json'

# Our own auto-login must not retry sooner than this after a logout
# (the ping-pong guard: a re-logout that soon means another device is
# using the account — never loop).
_PING_PONG_S = 15 * 60

# The Login action's own failure marks (recorded live): a wrong
# password OR a wrong isboss flag answers 「用户名或密码错误」; a
# wrong PASSWORD additionally carries the lockout counter
# 「还有N次将锁定」 (the official doc's example).
WRONG_CREDENTIALS_MARKS = ('用户名或密码错误', '密码错误')
LOCKOUT_COUNTER_MARKS = ('次将锁定',)


# Auto-login hints (zh, the BitBrowser message convention). The
# vendor's own msg rides along VERBATIM (never a credential) with its
# trailing sentence punctuation stripped, so a composed hint never
# shows 「。。」.
NO_CREDENTIALS_HINT = (
    '站斧未登录且没有保存的账号密码。请在设置里填写站斧账号和密码，'
    '或在站斧客户端里手动登录'
)
KICK_HINT = (
    '这个站斧账号可能已在另一台电脑登录，本机自动登录已暂停。请在站斧'
    '客户端里重新登录（或确认只在一台电脑上使用），然后重试'
)
WRONG_CREDENTIALS_HINT = (
    '站斧账号或密码不对，请在设置里重新填写（保存后只会再自动登录一次）'
)
#: A persisted refusal whose msg is NOT a wrong-credentials shape (a
#: rate limit, an account lock, an unknown reply) — the account is not
#: necessarily wrong, so the hint stays neutral.
OTHER_REFUSAL_HINT = (
    '站斧拒绝了自动登录：{msg}。自动登录已暂停：在站斧客户端里登录一次，'
    '或重新保存站斧账号后会再试一次。'
)
AUTO_LOGIN_FAILED_PREFIX = (
    '站斧自动登录没有成功，请手动打开站斧客户端登录一次，然后重试任务'
)


def compose_login_failure(msg: str) -> str:
    """A persisted Login refusal → the user-facing hint.

    The fix hint after the vendor's msg is picked by the msg's SHAPE:
    the wrong-credentials marks get the re-enter-the-account advice;
    anything else (a rate limit 「操作频繁」, an account lock, an
    unknown reply) gets the neutral auto-login-paused advice — telling
    a rate-limited user their password is wrong would send them
    re-saving a correct account."""
    clean = msg.rstrip('。．.!！?？ \t')
    if not clean:
        return AUTO_LOGIN_FAILED_PREFIX
    if is_wrong_credentials(clean):
        return f'站斧自动登录失败：{clean}。{WRONG_CREDENTIALS_HINT}'
    return OTHER_REFUSAL_HINT.format(msg=clean)


def is_wrong_credentials(msg: str) -> bool:
    """Whether a Login failure msg says the credentials (or the
    isboss flag) were wrong — the only failure a flag flip or a
    re-saved account can fix."""
    return any(mark in msg for mark in WRONG_CREDENTIALS_MARKS)


def has_lockout_counter(msg: str) -> bool:
    """Whether the msg carries the wrong-password lockout counter
    (「还有N次将锁定」) — a REAL wrong password, never a flag
    mismatch; the one shape that must never be retried."""
    return any(mark in msg for mark in LOCKOUT_COUNTER_MARKS)


class LoginState:
    """The vendor-owned, per-machine login policy state.

    ``kicked_at``: a suspected device conflict — no auto-login until
    a sign-in we did not do is observed. ``last_auto_login``: when OUR
    last auto-login ran (the ping-pong guard reads it). ``isboss`` +
    ``isboss_user``: the flag that last WORKED, keyed by the saved
    username's hash (a new account resets it to the 员工 default).
    ``wrong_creds`` + ``wrong_creds_msg``: the saved credentials pair
    (by hash) that already failed a real Login — no further attempts
    on ANY later flow until the saved pair changes or a sign-in we
    did not do is observed (five wrong passwords lock the account:
    every task must not burn one more try). The file is small, JSON,
    and rewritten atomically (a torn write reads as "no state", which
    only ever allows an auto-login attempt).
    """

    def __init__(self, path: Path):
        self._path = path
        self._data = self._read()
        if not self._data.get('salt'):
            # A random per-file salt (generated once, stored beside
            # the state it keys): the credentials/username keys are
            # HMAC digests, so nothing at rest is a bare hash of the
            # password an offline guesser could test.
            self._data['salt'] = secrets.token_hex(16)
            self._write()

    def creds_key(self, username: str, password: str) -> str:
        """A salted, non-reversible key for the SAVED credentials pair
        (never the plaintext). The wrong-credentials refusal is keyed
        by it, so re-saving the account re-enables exactly one
        attempt."""
        return self._hmac(f'{username}\0{password}')

    def user_key(self, username: str) -> str:
        """A salted key for the saved USERNAME alone — the working
        isboss flag is keyed by it, so changing the account resets the
        flag but changing only the password keeps it."""
        return self._hmac(username)

    def _hmac(self, value: str) -> str:
        return hmac.new(
            self._data['salt'].encode('utf-8'),
            value.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()[:16]

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.warning(
                'zhanfu login state %s unreadable, starting empty: %s',
                self._path,
                e,
            )
            return {}
        if isinstance(data, dict):
            return data
        logger.warning(
            'zhanfu login state %s is not an object, starting empty',
            self._path,
        )
        return {}

    def _write(self) -> None:
        """Atomic (temp file + ``os.replace``): a crash mid-write must
        never truncate the live file — a lost refusal record only ever
        allows an auto-login attempt."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + '.tmp')
        tmp.write_text(json.dumps(self._data), encoding='utf-8')
        os.replace(tmp, self._path)

    # ── the policy questions ────────────────────────────────────────

    def refuse_auto_login(self, creds: str) -> str | None:
        """Why auto-login must NOT run now (a hint), or None if it may.

        Three refusals: the SAVED credentials already failed a real
        Login (keyed by their hash — re-saving the pair re-enables
        exactly one attempt, and a sign-in we did not do lifts it); a
        recorded device conflict stands until such a sign-in; and our
        last auto-login being < 15 min ago (a re-logout that soon is
        another device, never a loop).
        """
        wrong = self._data.get('wrong_creds')
        if wrong is not None and wrong == creds:
            return 'wrong-credentials'
        if self._data.get('kicked_at') is not None:
            return 'kick'
        last = self._data.get('last_auto_login')
        if last and time.time() - float(last) < _PING_PONG_S:
            return 'ping-pong'
        return None

    def wrong_credentials_msg(self) -> str:
        """The vendor msg recorded with the wrong-credentials refusal
        (站斧's own words, e.g. the lockout counter — never a
        credential), shown on every later refusal."""
        return str(self._data.get('wrong_creds_msg') or '')

    # ── the state transitions ────────────────────────────────────────

    def record_kick(self) -> None:
        self._data['kicked_at'] = time.time()
        self._write()

    def record_auto_login(self) -> None:
        self._data['last_auto_login'] = time.time()
        self._write()

    def record_signed_in(self) -> None:
        """A successful login we may or may not have driven: the kick
        and wrong-credentials refusals only ever lift on a sign-in,
        and ours counts too (the user may have fixed the account or
        the other device in between)."""
        changed = False
        if self._data.get('kicked_at') is not None:
            self._data['kicked_at'] = None
            changed = True
        if self._data.get('wrong_creds') is not None:
            self._data['wrong_creds'] = None
            self._data['wrong_creds_msg'] = None
            changed = True
        if changed:
            self._write()

    def record_wrong_credentials(self, creds: str, msg: str) -> None:
        """The saved credentials pair failed a real Login — refuse
        every later attempt on the SAME pair (a hash, never the
        plaintext; the msg is 站斧's own text, never a credential)."""
        self._data['wrong_creds'] = creds
        self._data['wrong_creds_msg'] = msg
        self._write()

    # ── the isboss flag that last worked ────────────────────────────

    def isboss(self, user: str) -> bool:
        """The 老板/员工 flag of the last SUCCESSFUL login, keyed by
        the saved username (员工 — ``False`` — until a flip proved
        otherwise; a new account resets it)."""
        if self._data.get('isboss_user') != user:
            return False
        return bool(self._data.get('isboss', False))

    def record_isboss(self, isboss: bool, user: str) -> None:
        if self._data.get('isboss') != isboss or (
            self._data.get('isboss_user') != user
        ):
            self._data['isboss'] = isboss
            self._data['isboss_user'] = user
            self._write()


def load_login_state(vibe_home: Path) -> LoginState:
    """The policy state under ``vibe_home`` (VIBE_SELLER_DIR)."""
    return LoginState(vibe_home / _POLICY_FILE)
