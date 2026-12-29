"""Call a store's ``browser-use`` wrapper the way an agent's tool does."""

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile


def daemon_pid(runtime_dir: Path, session: str) -> int:
    """The recorded pid of a session's browser-harness daemon."""
    pid_file = runtime_dir / f'bu-{session}.pid'
    record = pid_file.read_text(encoding='utf-8').strip()
    return int(json.loads(record)['pid'] if record[:1] == '{' else record)


def run_wrapper(
    wrapper: Path,
    code: str = '',
    *flags: str,
    task_id: str | None = None,
    session_id: str | None = None,
) -> tuple[int, str, str]:
    """One wrapper call, the way an agent's tool call makes it.

    Output goes to FILES, not pipes: a call that starts a daemon leaves a
    detached process holding the wrapper's stdout, which would keep a pipe
    open until the daemon dies.
    """
    env = {**os.environ}
    for var in ('BU_NAME', 'BU_CDP_WS', 'BU_CDP_URL', 'VIBE_TASK_ID'):
        env.pop(var, None)
    if task_id:
        env['VIBE_TASK_ID'] = task_id
    if session_id:
        env['CLAUDE_CODE_SESSION_ID'] = session_id
    with tempfile.TemporaryDirectory() as tmp:
        files = {name: Path(tmp) / name for name in ('in', 'out', 'err')}
        files['in'].write_text(code, encoding='utf-8')
        with (
            open(files['in'], encoding='utf-8') as stdin,
            open(files['out'], 'w', encoding='utf-8') as stdout,
            open(files['err'], 'w', encoding='utf-8') as stderr,
        ):
            proc = subprocess.Popen(
                [str(wrapper), *flags],
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                env=env,
                start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                proc.wait(timeout=30)
                raise AssertionError('wrapper call did not finish') from None
        return (
            rc,
            files['out'].read_text(errors='replace', encoding='utf-8'),
            files['err'].read_text(errors='replace', encoding='utf-8'),
        )


def wrapper_result(rc: int, out: str, err: str) -> dict:
    """The ``RESULT <json>`` line of a call that has to succeed."""
    assert rc == 0, f'rc={rc}\nstdout={out[-800:]}\nstderr={err[-800:]}'
    match = re.search(r'^RESULT (.+)$', out, re.M)
    assert match, f'no RESULT line: {out[-800:]}'
    return json.loads(match.group(1))
