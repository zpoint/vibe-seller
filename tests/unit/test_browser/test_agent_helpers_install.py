"""``ensure_agent_helpers`` is safe to run from several writers at once.

Every wrapper writer calls it, so two servers on one home (or two test
workers) install the same file at the same moment. With one shared
staging name the second rename found the temp file already moved and the
wrapper was never written.
"""

import concurrent.futures
from pathlib import Path
import threading

import pytest

from app.browser import wrapper_files

pytestmark = pytest.mark.unit

_WRITERS = 8
_ROUNDS = 25


def test_concurrent_installs_all_succeed(tmp_path, monkeypatch):
    workspace = tmp_path / 'bh-agent'
    workspace.mkdir()
    monkeypatch.setattr(wrapper_files, 'BH_AGENT_WORKSPACE', workspace)
    target = workspace / 'agent_helpers.py'
    barrier = threading.Barrier(_WRITERS)

    def writer():
        barrier.wait()
        for _ in range(_ROUNDS):
            # A fresh install each time: the content check would
            # otherwise skip the write.
            target.unlink(missing_ok=True)
            wrapper_files.ensure_agent_helpers()

    with concurrent.futures.ThreadPoolExecutor(_WRITERS) as pool:
        futures = [pool.submit(writer) for _ in range(_WRITERS)]
        for future in futures:
            future.result(timeout=60)

    assert target.read_bytes() == (
        wrapper_files._AGENT_HELPERS_SOURCE.read_bytes()
    )
    assert not list(workspace.glob('*.tmp')), 'a staging file was left behind'


def test_every_passkey_window_is_installed_beside_the_helpers(
    tmp_path, monkeypatch
):
    """The sign-in script finds them by ``*_window.py`` in that folder."""
    monkeypatch.setattr(wrapper_files, 'BH_AGENT_WORKSPACE', tmp_path)
    wrapper_files.ensure_agent_helpers()
    installed = {p.name: p.read_bytes() for p in tmp_path.glob('*_window.py')}
    adapters = Path(wrapper_files.__file__).with_name('adapters')
    shipped = adapters / 'feikua_passkey_window.py'
    assert installed == {shipped.name: shipped.read_bytes()}
