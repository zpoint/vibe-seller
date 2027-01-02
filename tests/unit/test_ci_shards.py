"""The shards ci.yml runs hold every unit, workflow and integration file.

scripts/ci_shard.py decides which files one shard runs, ci.yml which
shards there are. A shard missing from the matrix, or a count that does
not match it, would leave files that no CI job runs.
"""

from collections import Counter
from pathlib import Path
import re

import pytest
import yaml

from scripts import ci_shard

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
