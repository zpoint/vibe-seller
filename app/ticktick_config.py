"""TickTick/Dida365 connection settings, stored per install.

The connection lives in ``config/event_backends.json`` under the
``dida365`` key. The file name is historical — it was shared with the
event-sync backends, which no longer exist — and is kept so existing
installs keep their connection. Only the ``dida365`` entry is read or
written; other keys in the file are preserved untouched.
"""

import json
import logging

from app.config import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

DIDA365_CONFIG_PATH = VIBE_SELLER_DIR / 'config' / 'event_backends.json'
_CONFIG_KEY = 'dida365'


def load_dida365_config() -> dict:
    """Load the dida365 connection entry ({} when absent/unreadable)."""
    if not DIDA365_CONFIG_PATH.exists():
        return {}
    try:
        all_config = json.loads(DIDA365_CONFIG_PATH.read_text(encoding='utf-8'))
        return all_config.get(_CONFIG_KEY, {})
    except Exception:
        return {}


def save_dida365_config(config: dict) -> None:
    """Save the dida365 connection entry, preserving other keys."""
    DIDA365_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    all_config = {}
    if DIDA365_CONFIG_PATH.exists():
        try:
            all_config = json.loads(
                DIDA365_CONFIG_PATH.read_text(encoding='utf-8')
            )
        except Exception:
            pass

    all_config[_CONFIG_KEY] = config
    DIDA365_CONFIG_PATH.write_text(
        json.dumps(all_config, indent=2), encoding='utf-8'
    )
