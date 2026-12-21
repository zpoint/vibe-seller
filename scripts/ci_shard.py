"""Pick one shard of a test tier, balanced by measured file durations.

CI splits the slow tiers across a matrix of jobs so every job finishes in
about the same wall time. Tests in one file stay together (a shard is a
list of whole files), because some tests rely on a file's ordering.

    python scripts/ci_shard.py unit 1 4    # shard 1 of 4 of tests/unit
    python scripts/ci_shard.py workflow 2 6

The durations in scripts/ci_test_durations.json are seconds per test
file from a green CI run; a file the map does not name yet (a new test
file) gets that tier's average file duration, so it is not piled onto
one shard. The partition is deterministic: files are sorted by
(duration desc, path) and each goes to the currently lightest shard
(lowest index on a tie), so every shard job computes the same answer.
"""

from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DURATIONS = ROOT / 'scripts' / 'ci_test_durations.json'

TIERS = {
    'unit': 'tests/unit/**/test_*.py',
    'workflow': 'tests/workflow/test_*.py',
    'integration': 'tests/integration/test_*.py',
}


def _files(tier: str) -> list[str]:
    return sorted(
        p.relative_to(ROOT).as_posix()
        for p in map(Path, glob.glob(str(ROOT / TIERS[tier]), recursive=True))
    )


def shard_files(tier: str, group: int, splits: int) -> list[str]:
    durations = json.loads(DURATIONS.read_text(encoding='utf-8'))[tier]
    files = _files(tier)
    known = [durations[f] for f in files if f in durations]
    default = sum(known) / len(known) if known else 1.0
    weighted = sorted(
        ((durations.get(f, default), f) for f in files),
        key=lambda item: (-item[0], item[1]),
    )
    bins: list[list[str]] = [[] for _ in range(splits)]
    totals = [0.0] * splits
    for duration, path in weighted:
        idx = min(range(splits), key=lambda i: (totals[i], i))
        bins[idx].append(path)
        totals[idx] += duration
    # Longest first: xdist's loadfile hands work units out in collection
    # order, so starting with the longest files keeps both workers busy
    # until the end (a long file collected last starts late and forms
    # the tail).
    return bins[group - 1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tier', choices=sorted(TIERS))
    parser.add_argument('group', type=int, help='1-based shard number')
    parser.add_argument('splits', type=int, help='total shards')
    args = parser.parse_args()
    if not 1 <= args.group <= args.splits:
        parser.error('group must be between 1 and splits')
    print(' '.join(shard_files(args.tier, args.group, args.splits)))


if __name__ == '__main__':
    main()
