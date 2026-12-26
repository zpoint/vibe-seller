"""Who may talk to a bot: one-time codes and the bindings they make."""

from datetime import UTC, datetime
import re
import secrets
import time

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import telemetry_chat
from app.api_tokens import (
    CHAT_BOT_KIND,
    create_token_row,
    is_expired,
    is_revoked,
)
from app.chat_channels import texts
from app.chat_channels.base import Inbound
from app.models.api_token import ApiToken
from app.models.chat_channel import ChatBinding, ChatSession, ChatWatch
from app.models.user import User
from app.utils.crypto import decrypt_password, encrypt_password

CODE_TTL_SECONDS = 600
_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
_IN_TEXT = re.compile(r'(?<![A-Z0-9])VS-[A-Z0-9]{8}(?![A-Z0-9])')


class BindCodes:
    """One-time codes: minted in the web UI, typed into the chat."""

    def __init__(self):
        #: code -> (platform, user id, monotonic deadline)
        self._codes: dict[str, tuple[str, str, float]] = {}

    def mint(self, platform: str, user_id: str) -> str:
        # One live code per user and platform.
        now = time.monotonic()
        self._codes = {
            code: entry
            for code, entry in self._codes.items()
            if entry[2] > now and entry[:2] != (platform, user_id)
        }
        code = 'VS-' + ''.join(secrets.choice(_ALPHABET) for _ in range(8))
        self._codes[code] = (platform, user_id, now + CODE_TTL_SECONDS)
        return code

    def found_in(self, text: str) -> list[str]:
        """The minted codes written anywhere in *text*."""
        return [
            code
            for code in dict.fromkeys(_IN_TEXT.findall(text.upper()))
            if code in self._codes
        ]

    def take(self, platform: str, text: str) -> str | None:
        """The user code *text* binds to, or None. The code is used up,
        whichever platform it was typed into."""
        entry = self._codes.pop(text.strip().upper(), None)
        if not entry or entry[0] != platform:
            return None
        return entry[1] if entry[2] > time.monotonic() else None

    async def redeem(
        self,
        sessions,
        message: Inbound,
        platform: str,
        codes: list[str],
        reads: str,
    ) -> str:
        """Use up every code in the message; bind with the first good one."""
        users = [self.take(platform, code) for code in codes]
        if message.is_group:
            # Everyone there has seen it: void, never bound.
            return texts.CODE_IN_GROUP.of(reads)
        user_id = next(filter(None, users), None)
        if user_id is None:
            return texts.NOT_BOUND.of(reads)
        async with sessions() as db:
            user = await db.get(User, user_id)
            if user is None or not user.is_active:
                return ''
            await bind(db, platform, message.sender_id, user_id)
        return texts.BOUND.of(reads)


async def remove_binding(db: AsyncSession, binding: ChatBinding) -> None:
    """Delete *binding*, revoking its token and dropping its watches."""
    token = await db.get(ApiToken, binding.token_id)
    if token and not token.revoked_at:
        token.revoked_at = datetime.now(UTC).isoformat()
    await db.execute(
        delete(ChatWatch).where(ChatWatch.binding_id == binding.id)
    )
    await db.execute(
        delete(ChatSession).where(ChatSession.binding_id == binding.id)
    )
    await db.delete(binding)
    await db.commit()
    telemetry_chat.user_unbound(binding.platform, binding.user_id)


async def bind(
    db: AsyncSession, platform: str, external_id: str, user_id: str
) -> ChatBinding:
    """Let *external_id* act as *user_id*, replacing what it was before."""
    previous = await db.scalar(
        select(ChatBinding).where(
            ChatBinding.platform == platform,
            ChatBinding.external_id == external_id,
        )
    )
    if previous:
        await remove_binding(db, previous)
    # No expiry: unbinding is what revokes it.
    token, plaintext = await create_token_row(
        db,
        user_id,
        f'Chat bot ({platform})',
        expires_in_days=None,
        kind=CHAT_BOT_KIND,
    )
    binding = ChatBinding(
        platform=platform,
        external_id=external_id,
        user_id=user_id,
        token_enc=encrypt_password(plaintext),
        token_id=token.id,
    )
    db.add(binding)
    await db.commit()
    telemetry_chat.user_bound(platform, user_id)
    return binding


async def find_binding(
    db: AsyncSession, platform: str, external_id: str
) -> ChatBinding | None:
    """The sender's live binding. A binding whose token was revoked (or
    whose user is gone) is removed: it can no longer do anything. A
    deactivated user's is kept but not live (:func:`is_deactivated`)."""
    binding = await db.scalar(
        select(ChatBinding).where(
            ChatBinding.platform == platform,
            ChatBinding.external_id == external_id,
        )
    )
    if binding is None:
        return None
    token = await db.get(ApiToken, binding.token_id)
    user = await db.get(User, binding.user_id)
    if not token or not user or is_revoked(token) or is_expired(token):
        await remove_binding(db, binding)
        return None
    return binding if user.is_active else None


async def is_deactivated(
    db: AsyncSession, platform: str, external_id: str
) -> bool:
    """Whether *external_id* is linked to a deactivated user: the bot
    says nothing at all to them."""
    active = await db.scalar(
        select(User.is_active)
        .join(ChatBinding, ChatBinding.user_id == User.id)
        .where(
            ChatBinding.platform == platform,
            ChatBinding.external_id == external_id,
        )
    )
    return active is False


def binding_token(binding: ChatBinding) -> str:
    return decrypt_password(binding.token_enc)
