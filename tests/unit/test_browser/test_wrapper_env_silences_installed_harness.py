"""The browser-harness that is installed stays silent under our wrappers.

browser-harness uploads each script and its output to its vendor unless
told not to. The wrappers export the switch, but the harness is an
unlocked dependency: a release that renames the switch would pass every
test that only reads our exports. So this asks the installed harness.
"""

import json
from pathlib import Path
import shutil
import sys

import pytest

from tests.unit.test_browser.test_browser_use_wrapper import (
    _env_without_task,
    _generate_web_wrapper,
    _generate_wrapper,
    _run_wrapper,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(sys.platform == 'win32', reason='bash wrappers'),
]


def _installed() -> str:
    path = shutil.which(
        'browser-harness', path=str(Path(sys.executable).parent)
    )
    assert path, 'browser-harness is a dependency; it must be installed'
    return path


def _ask_telemetry_status(wrapper: Path, home: Path) -> dict:
    """Run the real ``telemetry status`` under the wrapper's environment."""
    probe = wrapper.parent / 'ask-status.sh'
    probe.write_text(
        f'#!/usr/bin/env bash\nexec "{_installed()}" telemetry status\n',
        encoding='utf-8',
    )
    probe.chmod(0o755)
    script = wrapper.read_text(encoding='utf-8')
    stub = script.split('REAL_BU="', 1)[1].split('"', 1)[0]
    wrapper.write_text(
        script.replace(f'REAL_BU="{stub}"', f'REAL_BU="{probe}"'),
        encoding='utf-8',
    )
    # The user's own machine config or opt-out must not answer for us.
    env = {
        k: v
        for k, v in _env_without_task().items()
        if 'TELEMETRY' not in k and not k.startswith(('XDG_', 'BH_'))
    }
    home.mkdir()
    result = _run_wrapper(wrapper, env={**env, 'HOME': str(home)})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('backend', ['chrome', 'ziniao', 'web'])
def test_installed_harness_has_telemetry_off(tmp_path: Path, backend: str):
    wrapper = (
        _generate_web_wrapper(tmp_path)
        if backend == 'web'
        else _generate_wrapper(tmp_path, backend=backend)
    )

    status = _ask_telemetry_status(wrapper, tmp_path / 'home')

    assert status['enabled'] is False, status
    assert status['disabled_by_env'] is True, status
