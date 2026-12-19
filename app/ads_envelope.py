"""The ads service's error envelope: ``{"error": {"code": ...}}``."""

from __future__ import annotations

from typing import Any


def error_code(response: Any) -> str | None:
    """The service's own error code, when it answered in its envelope.

    ``/console`` and ``/ui`` answers carry ``{"error": {"code": ...}}``;
    anything else (FastAPI's plain ``detail``) names no code. The body
    decides, never the status.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get('error') if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    code = error.get('code')
    return code if isinstance(code, str) and code else None
