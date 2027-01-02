"""The shards ci.yml runs hold every unit, workflow and integration file.

scripts/ci_shard.py decides which files one shard runs, ci.yml which
shards there are. A shard missing from the matrix, or a count that does
not match it, would leave files that no CI job runs.
"""

from collections import Counter
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
import yaml

from scripts import ci_shard
from tests.conftest import split_longest_first

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
JOBS = {
    'unit': 'backend-unit-test-shards',
    'workflow': 'workflow-test-shards',
    'integration': 'integration-test-shards',
}


def _files_ci_runs(tier: str) -> list[str]:
    """The files of every shard in the tier's matrix, as its step asks."""
    ci = ROOT / '.github' / 'workflows' / 'ci.yml'
    job = yaml.safe_load(ci.read_text(encoding='utf-8'))['jobs'][JOBS[tier]]
    matrix = job['strategy']['matrix']
    shards = matrix.get('shard') or [e['shard'] for e in matrix['include']]
    (splits,) = re.findall(
        rf'ci_shard\.py {tier} \$\{{\{{ matrix\.shard \}}\}} (\d+)',
        '\n'.join(step.get('run', '') for step in job['steps']),
    )
    return [
        name
        for shard in shards
        for name in ci_shard.group_files(tier, str(shard), int(splits))
    ]


@pytest.mark.parametrize('tier', JOBS)
def test_every_file_runs_in_exactly_one_shard(tier):
    every = {
        p.relative_to(ROOT).as_posix() for p in ROOT.glob(ci_shard.TIERS[tier])
    }
    runs = Counter(_files_ci_runs(tier))
    assert sorted(every - runs.keys()) == []
    assert sorted(runs.keys() - every) == []
    assert [name for name, n in runs.items() if n > 1] == []


def test_split_files_start_their_longest_test_first(monkeypatch):
    """tests/conftest.py sorts a SPLIT run by these measurements."""
    durations = json.loads(ci_shard.DURATIONS.read_text(encoding='utf-8'))
    measured = {name.split('::')[0] for name in durations['split']}
    split = {
        name
        for groups in ci_shard.SPLIT.values()
        for files in groups.values()
        for name in files
    }
    assert measured == split

    names = sorted(durations['split'])
    items = [SimpleNamespace(nodeid=name) for name in names]
    monkeypatch.setenv('PYTEST_XDIST_WORKER_COUNT', '4')
    split_longest_first(items)
    seconds = [durations['split'][i.nodeid] for i in items]
    longest = sorted(seconds, reverse=True)
    # Each of the 4 workers opens with one long and one short test.
    assert seconds[0:8:2] == longest[:4]
    assert seconds[1:8:2] == longest[-4:]
    assert seconds[8:] == longest[4:-4]

    # Any other file in the run: the order is left alone.
    mixed = [SimpleNamespace(nodeid=n) for n in ['tests/unit/a.py::t', *names]]
    split_longest_first(mixed)
    assert [i.nodeid for i in mixed] == ['tests/unit/a.py::t', *names]
