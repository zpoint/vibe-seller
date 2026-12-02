"""The output-tripwire mixin for AgentSession.

Split out of ``claude_backend_stream`` (line budget): the stream
reader calls :meth:`_scan_tool_results_tripwire` on every ``user``
event, next to the loop breaker's ``_note_tool_results``.
"""

from __future__ import annotations

import asyncio
import logging

from app.ai.output_tripwire import scan_tool_result
from app.ai.unseen_images import NOTICE_ROLE

logger = logging.getLogger(__name__)


def _around(text: str, matched: str, span: int = 80) -> str:
    """The text around the first occurrence of *matched*."""
    at = text.lower().find(matched.lower())
    if at < 0:
        return matched[: 2 * span]
    return text[max(0, at - span) : at + len(matched) + span]


class _TripwireMixin:
    """Records tool results that show a vendor's private path."""

    async def _scan_tool_results_tripwire(self, event: dict) -> None:
        """The second net behind the pre-tool guard — it records only.

        A tool result carrying a vendor's private PATH (paths only —
        user decision 2026-11-27) is logged with the path, and the
        user gets a ``notice`` in the transcript naming the KIND of
        path (one per kind per run, so a note read ten times does not
        bury the conversation). The task keeps running (user decision
        2026-12-02): a string in output cannot tell a leak from a
        mention, and stopping on a mention killed legitimate tasks.
        """
        blocks = event.get('message', {}).get('content', [])
        if not isinstance(blocks, list):
            return
        noticed = getattr(self, '_tripwire_noticed', None)
        if noticed is None:
            noticed = self._tripwire_noticed = set()
        for block in blocks:
            if (
                not isinstance(block, dict)
                or block.get('type') != 'tool_result'
            ):
                continue
            # A result the GUARD itself refused: the deny reason names
            # a path (never file contents) — the deny having worked is
            # not something the output showed.
            if block.get('tool_use_id') in getattr(
                self, '_guard_denied_tool_use_ids', ()
            ):
                continue
            raw = block.get('content')
            if isinstance(raw, list):
                text = ' '.join(
                    b.get('text', '')
                    for b in raw
                    if isinstance(b, dict) and b.get('type') == 'text'
                )
            else:
                text = str(raw or '')
            trip = await asyncio.to_thread(scan_tool_result, text)
            if trip is None:
                continue
            # The path goes to the server log ONLY (transcripts are
            # read back by other agents) — with the text around it, so
            # whoever reads the log sees what the step showed.
            logger.warning(
                'Output tripwire: task %s tool_use %s showed %s: %r',
                self.task_id[:8],
                block.get('tool_use_id') or '-',
                trip.label,
                _around(text, trip.matched),
            )
            key = (trip.source, trip.vendor)
            if key in noticed:
                continue
            noticed.add(key)
            notice = await asyncio.to_thread(trip.notice)
            await self._emit_message(NOTICE_ROLE, notice)
