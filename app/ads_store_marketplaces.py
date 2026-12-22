"""Where a store advertises, added to where it sells.

The ads service's authorized marketplaces are Amazon's own word that a
store is on Amazon there (``ads_client._apply``).
"""

from __future__ import annotations

import json

from app.models.store import Store


def record_marketplaces(store: Store, marketplaces: list[str]) -> bool:
    """Add Amazon and the marketplaces the store advertises on to its
    platform and country lists. Returns whether anything changed.

    An authorized Ads profile is Amazon's own word that the store is on
    Amazon in that marketplace — firmer than the lists, which a person or
    an AI guessed. So they are added. Nothing is ever removed: advertising
    nowhere is not the same as selling nowhere, and an unbound or expired
    authorization says nothing about where the store sells.
    """
    if not marketplaces:
        return False
    platforms = _json_list(store.platforms)
    countries = _json_list(store.countries)
    try:
        by_platform = json.loads(store.platform_countries or '{}')
    except (ValueError, TypeError):
        by_platform = {}
    if not isinstance(by_platform, dict):
        by_platform = {}
    amazon = list(by_platform.get('amazon') or [])

    before = (list(platforms), list(countries), list(amazon))
    if 'amazon' not in platforms:
        platforms.append('amazon')
    for code in sorted({m.upper() for m in marketplaces}):
        if code not in countries:
            countries.append(code)
        if code not in amazon:
            amazon.append(code)
    if (platforms, countries, amazon) == before:
        return False

    by_platform['amazon'] = amazon
    store.platforms = json.dumps(platforms)
    store.countries = json.dumps(countries)
    store.platform_countries = json.dumps(by_platform)
    return True


def _json_list(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or '[]')
    except (ValueError, TypeError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []
