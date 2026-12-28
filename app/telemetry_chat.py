"""Telemetry for chat channels (a bot the user chats with).

Anonymous, see ``app.telemetry``: platform and chat type are fixed
enums, the person is ``user_hash``. Message text, file names, chat ids
and bot credentials are never sent.
"""

from app import telemetry
from app.telemetry_events import ChatDisconnectReason, TelemetryEvent


def _chat_type(is_group: bool) -> str:
    return 'group' if is_group else 'private'


def channel_connected(platform: str) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_CHANNEL_CONNECTED, {'platform': platform}
    )


def channel_disconnected(platform: str, reason: str) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_CHANNEL_DISCONNECTED,
        {
            'platform': platform,
            'reason': ChatDisconnectReason.bucket(reason),
        },
    )


def user_bound(platform: str, user_id: str) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_USER_BOUND,
        {'platform': platform, 'user_hash': telemetry.user_hash(user_id)},
    )


def user_unbound(platform: str, user_id: str) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_USER_UNBOUND,
        {'platform': platform, 'user_hash': telemetry.user_hash(user_id)},
    )


def message_received(
    platform: str, *, is_group: bool, has_file: bool, user_id: str
) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_MESSAGE_RECEIVED,
        {
            'platform': platform,
            'chat_type': _chat_type(is_group),
            'has_file': has_file,
            'user_hash': telemetry.user_hash(user_id),
        },
    )


def reply_sent(
    platform: str,
    *,
    is_group: bool,
    outcome: str,
    seconds: float,
    sent_file: bool,
) -> None:
    telemetry.send(
        TelemetryEvent.CHAT_REPLY_SENT,
        {
            'platform': platform,
            'chat_type': _chat_type(is_group),
            'outcome': outcome,
            'duration_bucket': telemetry.duration_bucket(seconds),
            'sent_file': sent_file,
        },
    )
