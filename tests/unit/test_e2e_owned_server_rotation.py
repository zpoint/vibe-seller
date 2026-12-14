"""``owned_server_provider`` rotates providers run-globally.

The bug this pins: the owned-server slot was a PER-WORKER counter, so
every worker's first owned server took ``providers[0]`` — in one CI
run all 7 ``own0`` servers landed on the same provider, which then
carried half the run's tasks. The slot is now a run-global file
counter (one ``O_EXCL`` file per slot, the ``_ANSWER_CLAIMS`` tempdir
pattern), so the first ``len(map)`` owned servers each get a distinct
key. Checked here rather than in the e2e tier: two simulated worker
processes are enough, no live server needed.
"""

import importlib
from pathlib import Path
import tempfile

import pytest

helpers = importlib.import_module('tests.e2e.e2e_helpers')


@pytest.fixture
def isolated_slots(monkeypatch, tmp_path):
    """A fresh slot dir + provider map; the module restored after."""
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.setenv('E2E_PROVIDER_MAP', 'minimax,glm,qwen_token')
    helpers = importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))
    yield helpers
    importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))


def _as_fresh_worker(monkeypatch, worker: str):
    """Reload the helpers as a freshly-started worker process."""
    monkeypatch.setenv('PYTEST_XDIST_WORKER', worker)
    return importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))


def test_two_workers_first_owned_servers_differ(isolated_slots, monkeypatch):
    # The negative control for the per-worker counter: two workers,
    # each claiming its FIRST owned server, must not share a provider.
    first = _as_fresh_worker(monkeypatch, 'gw1').owned_server_provider()
    second = _as_fresh_worker(monkeypatch, 'gw2').owned_server_provider()
    assert first[0] != second[0], (first, second)
    # The tag carries the run-global slot, so the skew is visible in
    # profile names (own0, own1, … across workers, not per worker).
    assert first[1].endswith('-own0') and second[1].endswith('-own1'), (
        first,
        second,
    )


def test_a_second_server_on_the_same_worker_rotates(
    isolated_slots, monkeypatch
):
    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'gw3')
    mod = importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))
    a = mod.owned_server_provider()
    b = mod.owned_server_provider()
    assert a[0] != b[0], (a, b)


def test_an_oversubscribed_run_wraps(isolated_slots, monkeypatch):
    # More owned servers than map entries: the cycle repeats, as ever.
    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'gw4')
    mod = importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))
    seen = [mod.owned_server_provider()[0] for _ in range(4)]
    assert seen[0] == seen[3], seen
    assert len(set(seen[:3])) == 3, seen


def test_no_map_configures_nothing(isolated_slots, monkeypatch):
    monkeypatch.delenv('E2E_PROVIDER_MAP')
    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'gw5')
    mod = importlib.reload(importlib.import_module('tests.e2e.e2e_helpers'))
    provider, tag = mod.owned_server_provider()
    assert provider == ''
    assert tag.startswith('gw5-own'), tag


def test_slot_files_live_under_the_tempdir(isolated_slots, monkeypatch):
    _as_fresh_worker(monkeypatch, 'gw6').owned_server_provider()
    _as_fresh_worker(monkeypatch, 'gw7').owned_server_provider()
    slot_dir = Path(tempfile.gettempdir()) / 'vibe-e2e-owned-slots'
    assert sorted(p.name for p in slot_dir.iterdir()) == ['0', '1']
