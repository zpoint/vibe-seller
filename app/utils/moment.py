"""The server's date and time, as every agent is shown it."""

from datetime import datetime


def moment(now: datetime | None = None) -> str:
    """The server's date and time, with its weekday and UTC offset."""
    when = (now or datetime.now()).astimezone()
    offset = when.strftime('%z')
    zone = f'UTC{offset[:3]}:{offset[3:]}' if offset else 'UTC'
    return f'{when.strftime("%Y-%m-%d %H:%M")} ({when.strftime("%A")}, {zone})'
