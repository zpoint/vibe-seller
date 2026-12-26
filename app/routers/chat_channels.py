"""Settings → Remote Control: chat bots the user talks to.

An admin pastes a bot's credentials (sealed, never returned); each user
links their own chat account with a one-time code. Every change is
refused for ``vst_`` tokens (``TOKEN_REFUSALS``).
"""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, require_admin
from app.chat_channels import follow
from app.chat_channels.bindings import CODE_TTL_SECONDS
from app.chat_channels.manager import chat_manager
from app.chat_channels.registry import ADAPTERS
from app.database import get_db
from app.models.chat_channel import ChatBinding, ChatChannel, ChatSession
from app.models.user import User
from app.utils.crypto import decrypt_password, encrypt_password

router = APIRouter(prefix='/api/chat-channels', tags=['chat-channels'])


class ChannelCredentials(BaseModel):
    credentials: dict[str, str]


def _known(platform: str) -> str:
    if platform not in ADAPTERS:
        raise HTTPException(status_code=404, detail='Unknown platform')
    return platform


def _other_bot(adapter, stored: str, values: dict[str, str]) -> bool:
    """Whether *values* name another bot than *stored* (a new secret for
    the same bot does not)."""
    try:
        before = json.loads(decrypt_password(stored))
    except Exception:
        return True
    return adapter.bot_identity(before) != adapter.bot_identity(values)


async def _unlink_all(db: AsyncSession, platform: str) -> None:
    linked = (
        await db.scalars(
            select(ChatBinding.id).where(ChatBinding.platform == platform)
        )
    ).all()
    for binding_id in linked:
        await chat_manager.unbind(binding_id)


@router.get('')
async def list_channels(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every platform: its form fields, its bot's state, linked accounts.

    A member sees their own links, an admin everyone's.
    """
    configured = set((await db.scalars(select(ChatChannel.platform))).all())
    query = select(ChatBinding, User).join(User, User.id == ChatBinding.user_id)
    if user.role != 'admin':
        query = query.where(ChatBinding.user_id == user.id)
    bindings = (await db.execute(query)).all()
    channels = []
    for platform, adapter in ADAPTERS.items():
        state, error = chat_manager.status(platform)
        channels.append({
            'platform': platform,
            'fields': [
                {'key': f.key, 'label': f.label, 'secret': f.secret}
                for f in adapter.fields
            ],
            'configured': platform in configured,
            'state': state,
            'error': error,
            'bindings': [
                {
                    'id': binding.id,
                    'username': owner.username,
                    'account': f'…{binding.external_id[-4:]}',
                }
                for binding, owner in bindings
                if binding.platform == platform
            ],
        })
    return channels


@router.put('/{platform}')
async def save_channel(
    platform: str,
    body: ChannelCredentials,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Store the bot's credentials and connect. Another bot's (a changed
    id) unlinks everyone: the links named accounts of the old one."""
    adapter = ADAPTERS[_known(platform)]
    values = {
        f.key: body.credentials.get(f.key, '').strip() for f in adapter.fields
    }
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise HTTPException(
            status_code=400, detail=f'Missing: {", ".join(missing)}'
        )
    row = await db.get(ChatChannel, platform)
    if row is None:
        row = ChatChannel(platform=platform)
        db.add(row)
    elif _other_bot(adapter, row.credentials_enc, values):
        await chat_manager.disconnect(platform, reason='restarted')
        await _unlink_all(db, platform)
    row.credentials_enc = encrypt_password(json.dumps(values))
    # New credentials: no chat resumes what the old ones started.
    await follow.adopt(chat_manager, db, platform)
    linked = select(ChatBinding.id).where(ChatBinding.platform == platform)
    await db.execute(
        delete(ChatSession).where(ChatSession.binding_id.in_(linked))
    )
    await db.commit()
    await chat_manager.restart(platform)
    await follow.retire(chat_manager, platform)
    return {'ok': True}


@router.post('/{platform}/reconnect')
async def reconnect_channel(
    platform: str,
    _admin: User = Depends(require_admin),
):
    """Connect again after the platform stopped the bot."""
    await chat_manager.restart(_known(platform))
    return {'ok': True}


@router.delete('/{platform}')
async def remove_channel(
    platform: str,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Disconnect the bot, forget its credentials, unlink everyone."""
    await chat_manager.disconnect(_known(platform), reason='restarted')
    await _unlink_all(db, platform)
    row = await db.get(ChatChannel, platform)
    if row:
        await db.delete(row)
        await db.commit()
    return {'ok': True}


@router.post('/{platform}/bind-code')
async def bind_code(
    platform: str,
    user: User = Depends(get_current_user),
):
    """A one-time code to send the bot in a private chat."""
    code = chat_manager.codes.mint(_known(platform), user.id)
    return {'code': code, 'expires_in': CODE_TTL_SECONDS}


@router.delete('/bindings/{binding_id}')
async def unlink(
    binding_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Unlink a chat account: your own, or anyone's as an admin."""
    binding = await db.get(ChatBinding, binding_id)
    if binding is None or (user.role != 'admin' and binding.user_id != user.id):
        raise HTTPException(status_code=404, detail='Not linked')
    await chat_manager.unbind(binding_id)
    return {'ok': True}
