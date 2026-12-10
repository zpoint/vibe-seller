"""scripts/r2_publish.sh: copy release assets to R2, keep the newest few.

Driven against a stub ``aws`` that records its calls and lists a fixed
set of release prefixes.
"""

from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'r2_publish.sh'

_STUB = """#!/bin/bash
echo "$*" >> "$LOG"
if [ "$4" = ls ]; then
  for p in nightly v0.3.6 v0.4.0 v0.4.1 v0.4.2 v0.4.3 v0.4.10 v0.3.10; do
    printf '                           PRE %s/\\n' "$p"
  done
fi
"""


def _run(tmp_path: Path, *, creds: bool = True):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    (bindir / 'aws').write_text(_STUB, encoding='utf-8')
    (bindir / 'aws').chmod(0o755)
    asset = tmp_path / 'VibeSeller-Setup.exe'
    asset.write_bytes(b'x')
    log = tmp_path / 'log'
    env = {'PATH': f'{bindir}:/usr/bin:/bin', 'LOG': str(log)}
    if creds:
        env |= {
            'R2_ACCOUNT_ID': 'acct',
            'R2_ACCESS_KEY_ID': 'k',
            'R2_SECRET_ACCESS_KEY': 's',
        }
    proc = subprocess.run(
        ['bash', str(SCRIPT), 'v0.4.10', str(asset)],
        env=env,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    calls = log.read_text(encoding='utf-8').splitlines() if log.exists() else []
    return proc, calls


def test_the_asset_lands_under_its_tag(tmp_path):
    proc, calls = _run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert any(
        ' cp ' in c
        and c.endswith(
            's3://vibe-seller-releases/release/v0.4.10/VibeSeller-Setup.exe'
        )
        for c in calls
    )


def test_one_copy_per_channel_is_kept(tmp_path):
    """The newest stable by numeric order, not text order (0.4.10 >
    0.4.3), stays; every older stable goes; the nightly copy is never
    touched by a stable prune."""
    proc, calls = _run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    pruned = sorted(
        c.split('release/')[1].rstrip('/') for c in calls if ' rm ' in c
    )
    assert pruned == sorted([
        'v0.3.10',
        'v0.3.6',
        'v0.4.0',
        'v0.4.1',
        'v0.4.2',
        'v0.4.3',
    ])
    assert 'v0.4.10' not in pruned and 'nightly' not in pruned


def test_without_credentials_it_does_nothing_and_succeeds(tmp_path):
    """A fork or a missing secret must never fail a release."""
    proc, calls = _run(tmp_path, creds=False)
    assert proc.returncode == 0
    assert calls == []
