"""Settings names every chat platform in both languages."""

import json
from pathlib import Path

import pytest

from app.chat_channels.registry import ADAPTERS

pytestmark = pytest.mark.unit

LOCALES = Path(__file__).parents[2] / 'frontend/src/i18n/locales'


@pytest.mark.parametrize('language', ['en', 'zh'])
def test_every_registered_platform_has_a_name(language):
    text = (LOCALES / language / 'translation.json').read_text(encoding='utf-8')
    names = json.loads(text)['chatChannels']['platform']
    missing = [p for p in ADAPTERS if not names.get(p)]
    assert not missing, missing
