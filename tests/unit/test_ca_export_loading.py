"""The Custom Analytics helper never reports a half-loaded tile as data.

The whole script runs against a fake tile whose state changes with a fake
clock, so what is pinned is its answer, not its source.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HELPER = (
    Path(__file__).resolve().parents[2]
    / 'app/skills_v2/amazon-reports/scripts/bh_ca_export.py'
)
_RANGE = '2026/11/01 — 2026/11/30'


class _Tile:
    """What the page shows: loading, then rows or the no-rows overlay."""

    def __init__(self, loads_after, rows, kind='table'):
        self.now = 1000.0
        self.loads_after = loads_after
        self.rows = rows
        self.kind = kind
        self.applied_at = None
        self.exported_while_loading = None

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def loading(self):
        since = self.applied_at if self.applied_at is not None else 1000.0
        return self.now - since < self.loads_after

    def state(self):
        table = self.kind == 'table'
        ready = table and not self.loading()
        return {
            'tile': 'Sales',
            'period': _RANGE if self.applied_at is not None else 'YTD',
            'totals': 'Total 10' if ready and self.rows else '',
            'rows': self.rows if ready else 0,
            'export': table,
            'grid': table,
            'chart': self.kind == 'chart',
            'loading': self.loading(),
            'nodata': ready and not self.rows,
            'refetched': self.applied_at is not None and self.loads_after > 0,
        }

    def js(self, code):
        if 'return {tile:' in code:
            return self.state()
        if 'btn-export]");if(!e)' in code:
            self.exported_while_loading = self.loading()
            return [1, 1]
        # Only the popover's Apply ends in `.pop()`; the range dialog's
        # own Apply relabels and fetches nothing.
        if '应用' in code and '.pop();if(!e)' in code:
            self.applied_at = self.now
            return [1, 1]
        if code.startswith('var e='):
            return [1, 1]
        if code.startswith('return !!'):
            return False
        if code == 'return location.href':
            return 'https://sellercentral.example/custom-analytics'
        return None


def _run(monkeypatch, capsys, tile, ranged=False):
    monkeypatch.setenv('SC_HOST', 'sellercentral.example')
    for name, value in (('CA_START', '01'), ('CA_END', '30')):
        monkeypatch.setenv(name, f'2026/11/{value}' if ranged else '')
    monkeypatch.setattr('time.time', tile.time)
    monkeypatch.setattr('time.sleep', tile.sleep)
    names = (
        'cdp',
        'goto_url',
        'wait_for_load',
        'click_at_xy',
        'press_key',
        'type_text',
    )
    harness = {name: lambda *a, **k: None for name in names}
    harness['js'] = tile.js
    with pytest.raises(SystemExit):
        exec(_HELPER.read_text(encoding='utf-8'), harness)  # noqa: S102
    return json.loads(capsys.readouterr().out.split('RESULT ', 1)[1])


@pytest.mark.parametrize('ranged', [False, True])
def test_a_tile_still_loading_is_not_exported(monkeypatch, capsys, ranged):
    tile = _Tile(loads_after=500, rows=24)
    result = _run(monkeypatch, capsys, tile, ranged)
    assert (result['ok'], result['needs']) == (False, 'loading')
    assert tile.exported_while_loading is None


@pytest.mark.parametrize('ranged', [False, True])
@pytest.mark.parametrize('rows', [0, 24])
def test_a_loaded_tile_is_exported(monkeypatch, capsys, ranged, rows):
    tile = _Tile(loads_after=4, rows=rows)
    result = _run(monkeypatch, capsys, tile, ranged)
    assert (result['ok'], result['empty']) == (True, not rows)
    assert tile.exported_while_loading is False


@pytest.mark.parametrize('kind', ['chart', 'scorecard'])
def test_a_tile_without_export_says_so(monkeypatch, capsys, kind):
    tile = _Tile(loads_after=0, rows=0, kind=kind)
    assert _run(monkeypatch, capsys, tile)['needs'] == 'chart_tile'
