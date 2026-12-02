"""The server-side tripwire on tool OUTPUT — it records, never stops.

The pre-tool guard (:mod:`app.ai.vendor_guard`) is the enforcement: it
refuses a call BEFORE it runs, and the agent takes another route. This
is the second net. The server already reads every tool result for the
timeline, so it also checks each one for a vendor's declared private
path or a browser-profile database path, in any of its spellings. A
hit is RECORDED — a server-log line with the path, and a ``notice`` in
the task's transcript that tells the user, in their language, which
kind of private path a step's output showed. The task keeps running
(user decision, 2026-12-02).

Why it never stops the task: the match is a string in output text, and
output text cannot say where it came from. A knowledge note, a doc, a
task result read back through ``vibe_seller_list_tasks`` and a guard's
own refusal all NAME paths without accessing them. When a hit stopped
the task, one agent-written note quoting a refusal stopped every later
task that read it — the nightly catalog job and its retries included —
and the stop reason, naming the path, stopped every parent that read
the stopped task's error. Output that reached the model is out of our
control either way; stopping bought nothing a record does not.

MATCH SCOPE (user decision, 2026-11-27 — binding): PATHS ONLY. No key
or token formats, no content signatures (no hex shapes, no SQLite
header sniff, no ``moz_*`` table names): email bodies, CLI output and
page text contain arbitrary strings.

Per D-C3-1, profile-database names match only as path segments — a
cookie banner, an Amazon page dump saying "cookies" and a
``cookies-report.csv`` deliverable must not match. Vendor dir names
likewise match only as segments of an absolute path: the guard's
``find -name`` / trailing-``*`` glob heuristics read COMMAND syntax,
and in output ``-name`` runs on into prose (a catalog task's result
quoting its ``find … -name CATALOG.md`` and then listing
``ziniao-browser.md`` read as a ziniao glob). vibe-seller's OWN
server-state paths (the data dir, ``profiles.json``, the vendors tree)
are not matched at all: legitimate output names them all the time, and
access to them is the pre-tool guard's to refuse
(:mod:`app.ai.agent_lateral_guard`).

The notice names the KIND of match, never the path: transcripts are
read back by other agents, and the path belongs in the server log.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from app.ai.vendor_guard import (
    _PROFILE_DB_SEGMENT_RE,
    dir_name_segment_hits,
    vendor_matcher,
)
from app.browser.vendors import vendor_spec

#: The ``notice`` kind (``app/ai/unseen_images.NOTICE_ROLE`` messages).
PRIVATE_PATH_NOTICE = 'private_path_output'

#: What a hit's path belongs to.
SOURCE_VENDOR = 'vendor'
SOURCE_PROFILE_DB = 'profile_db'


@dataclass(frozen=True)
class Trip:
    """One matched private path in a tool result.

    ``source`` + ``vendor`` say WHAT matched (and key the one notice a
    run shows per kind); ``matched`` and ``at`` (its offset in the
    scanned text) are for the server log only.
    """

    source: str
    vendor: str | None
    matched: str
    at: int

    @property
    def label(self) -> str:
        """What matched, for the server log line."""
        if self.source == SOURCE_VENDOR:
            return f'a {self.vendor} private path'
        return 'a browser profile database path'

    def evidence(self, text: str, span: int = 80) -> str:
        """The scanned text around THIS match — the log's evidence
        (an earlier prose mention of the vendor is not the match)."""
        return text[max(0, self.at - span) : self.at + len(self.matched) + span]

    def notice(self) -> str:
        """The ``notice`` message body — the kind and the vendor's
        display names, never the path."""
        body: dict = {'kind': PRIVATE_PATH_NOTICE, 'source': self.source}
        if self.vendor:
            spec = vendor_spec(self.vendor)
            body['vendor_name_en'] = (
                spec.display_name_en if spec else self.vendor
            )
            body['vendor_name_zh'] = (
                spec.display_name_zh if spec else self.vendor
            )
        return json.dumps(body, ensure_ascii=False)


def scan_tool_result_all(text: str) -> list[Trip]:
    """Every distinct kind of private path in a tool result, each at
    its first occurrence, in the order they appear.

    One result can show several kinds (a vendor's path AND a browser
    login database, or two vendors); each gets its own record.
    """
    if not text:
        return []
    found: dict[tuple[str, str | None], Trip] = {}

    def keep(trip: Trip) -> None:
        key = (trip.source, trip.vendor)
        if key not in found or trip.at < found[key].at:
            found[key] = trip

    for key, name, at in dir_name_segment_hits(text):
        keep(Trip(SOURCE_VENDOR, key, name, at))
    lowered = text.lower()
    for key, regex in vendor_matcher().templates:
        mm = regex.search(lowered)
        if mm:
            keep(Trip(SOURCE_VENDOR, key, mm.group(0), mm.start()))
    m = _PROFILE_DB_SEGMENT_RE.search(text)
    if m:
        keep(Trip(SOURCE_PROFILE_DB, None, m.group(0), m.start()))
    return sorted(found.values(), key=lambda t: t.at)


def scan_tool_result(text: str) -> Trip | None:
    """The first private path in a tool result, else ``None``."""
    trips = scan_tool_result_all(text)
    return trips[0] if trips else None
