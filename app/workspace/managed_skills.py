"""Which skills this install manages — read-only to workspace writers.

A MANAGED skill is one whose directory belongs to something other than
the workspace, so a local edit is refused (and would be overwritten by
the next sync anyway):

* the **built-in** skills the maintainer syncs into the workspace
  (``.sync_meta.json`` -> ``synced_skills``), replaced when the
  built-ins update;
* the **ads skill** (:data:`ADS_SKILL`), delivered by the bound ads
  service (``app.ads_skill``) and refreshed on every service update.

This module is the ONE definition of that set and of the refusal a
writer gets (:func:`refusal`). Every skill-write path asks it:

* the agent's one-passage edit (``app/workspace/skill_edit.py``);
* create / save / delete / list / structured listing
  (``skills_manager.py``, ``structured_listing.py``);
* the workspace file tools — write, delete, reset
  (``WorkspacePaths.reject_managed_skill_write``).

A correction to a managed skill goes in its correction file
(``app/workspace/corrections.py``), never in the skill itself.
"""

from __future__ import annotations

import json
from pathlib import Path

#: The ads API skill, delivered by the bound ads service. Named here so
#: the workspace layer knows the slug without importing the ads
#: transport stack; ``app.ads_skill`` and ``app.ads_routing`` take it
#: from this module.
ADS_SKILL = 'amazon-ads-api'

#: Slugs a connected service delivers and refreshes. Managed even while
#: the skill is not installed: a user skill saved under the slug would
#: be replaced without a word the first time the service installs it.
SERVICE_SKILLS = frozenset({ADS_SKILL})

#: The file recording which skills the maintainer sync installed.
SYNC_META = '.sync_meta.json'

#: The ads service route an agent can report a gap to (the service's
#: POST /feedback). Named in the ads skill's refusal so a gap found in
#: what the service answers has a way back to the service.
FEEDBACK_ROUTE = '/feedback'


def synced_skills(root: Path) -> set[str]:
    """Slugs the built-in skill sync shipped (``.sync_meta.json``)."""
    meta = root / '.claude' / 'skills' / SYNC_META
    try:
        data = json.loads(meta.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    return {s for s in data.get('synced_skills', []) if isinstance(s, str)}


def managed_skills(root: Path) -> set[str]:
    """Every slug this install manages (read-only to workspace writers)."""
    return synced_skills(root) | SERVICE_SKILLS


def is_managed(root: Path, slug: str) -> bool:
    """Whether *slug* is a managed (read-only) skill."""
    return (slug or '').lower() in managed_skills(root)


def refusal(root: Path, slug: str) -> str | None:
    """Why a workspace writer refuses *slug*, or None if it is user-space.

    One message for every write path: what kind of skill it is, where
    its corrections go instead, and — for the ads skill — that a gap
    in what the service itself answers can also be reported to the
    service. Phrases it as guidance: the reader is an agent deciding
    what to do next.
    """
    slug = (slug or '').lower()
    if slug in synced_skills(root):
        what = 'a built-in skill'
        fate = 'replaced when the built-in skills update'
    elif slug in SERVICE_SKILLS:
        what = 'the skill delivered by the ads service'
        fate = 'refreshed from the service, so a local edit is lost'
    else:
        return None
    # Imported here: corrections uses managed_skills for its targets.
    from app.workspace import corrections  # noqa: PLC0415

    message = (
        f'{slug!r} is {what}: it is read-only here and {fate}. Record '
        f'what is wrong in {corrections.for_skill(slug)} instead, and '
        'keep your own notes in a new skill with a different slug.'
    )
    if slug in SERVICE_SKILLS:
        message += (
            ' If the ads service itself answered wrongly, you can also '
            f'report the gap to it with POST {FEEDBACK_ROUTE}.'
        )
    return message
