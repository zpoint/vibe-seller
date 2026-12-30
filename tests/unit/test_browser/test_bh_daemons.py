"""The ``bu-<BU_NAME>.pid`` record has two shapes; both must parse.

browser_harness gained a second pid-record shape mid-0.13: alongside
the plain integer every version writes, browser-use >= 0.13.9
publishes the spawn-lock record ``{"pid": N, "started": <fingerprint>}``
(local-Chrome spawn path) and the daemon retains it. A parser that
assumed the plain int read those records as corrupt — and the callers
then unlinked a live daemon's identity files without killing it (the
daemon leaked, invisible to the reaper). These tests pin the parser
against every shape the runtime actually writes, plus the garbage that
must never yield a wrong pid.
"""

import json

import pytest

from app.ai.claude_backend import AgentSession
from app.browser.bh_daemons import (
    iter_pidfiles,
    kill_bh_daemons,
    parse_pid_record,
)

pytestmark = pytest.mark.unit


class TestParsePidRecord:
    def test_plain_int_record(self):
        # browser-harness <= 0.1.9 (browser-use <= 0.13.8) and the
        # daemon's own rewrite.
        assert parse_pid_record('12345\n') == 12345

    def test_json_fingerprint_record(self):
        # browser-harness >= 0.1.12 (browser-use >= 0.13.9):
        # admin._publish_pid writes this, daemon._publish_own_pid keeps it.
        record = json.dumps({'pid': 12345, 'started': 'Mon Jan 1'})
        assert parse_pid_record(record) == 12345

    def test_json_record_with_string_pid(self):
        assert parse_pid_record('{"pid": "12345"}') == 12345

    def test_first_field_wins_for_multi_field_plain_record(self):
        assert parse_pid_record('12345 Mon Jan 1') == 12345

    def test_garbage_yields_none_not_a_wrong_pid(self):
        for text in (
            '',
            '   ',
            'not-a-pid',
            '{"pid": "abc"}',
            '[]',
            '{}',
            # bool/float payloads must never parse as PID 0/1
            '{"pid": true}',
            '{"pid": false}',
            '{"pid": 1.9}',
            '{"pid": 1.0}',
            # int() accepts underscores and signs — a "str of digits" is
            # exactly [0-9]+, nothing more.
            '{"pid": "1_0"}',
            '{"pid": "+12"}',
            '{"pid": "-3"}',
        ):
            assert parse_pid_record(text) is None, text


class TestIterPidfiles:
    def test_yields_parsed_pid_for_both_record_shapes(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr('app.browser.bh_daemons.BH_RUNTIME_DIR', tmp_path)
        (tmp_path / 'bu-store-a1b2c3d4.pid').write_text('111', encoding='utf-8')
        (tmp_path / 'bu-store-a1b2c3d4.sock').touch()
        (tmp_path / 'bu-store-aux.pid').write_text(
            json.dumps({'pid': 222, 'started': 'x'}), encoding='utf-8'
        )
        got = {name: pid for name, pid, _pf, _sock in iter_pidfiles()}
        assert got == {'store-a1b2c3d4': 111, 'store-aux': 222}

    def test_reads_the_pre_fallback_runtime_after_a_long_home_move(
        self, tmp_path, monkeypatch
    ):
        current = tmp_path / 'current'
        legacy = tmp_path / 'legacy'
        current.mkdir()
        legacy.mkdir()
        (current / 'bu-store-a1b2c3d4.pid').write_text('111', encoding='utf-8')
        (legacy / 'bu-old-b2c3d4e5.pid').write_text('222', encoding='utf-8')
        monkeypatch.setattr('app.browser.bh_daemons.BH_RUNTIME_DIR', current)
        monkeypatch.setattr(
            'app.browser.bh_daemons.BH_LEGACY_RUNTIME_DIR', legacy
        )
        got = {name: pid for name, pid, _pf, _sock in iter_pidfiles()}
        assert got == {'store-a1b2c3d4': 111, 'old-b2c3d4e5': 222}


async def test_stopping_a_daemon_keeps_the_sessions_tab_ownership(
    tmp_path, monkeypatch
):
    """An agent can stop while its task goes on (a wait, a restart): the
    next daemon of the session reads its tabs from ``.owners.json``."""
    monkeypatch.setattr('app.browser.bh_daemons.BH_RUNTIME_DIR', tmp_path)
    monkeypatch.setattr('app.browser.bh_daemons.BH_LEGACY_RUNTIME_DIR', None)
    owners = tmp_path / 'bu-store-a1b2c3d4.owners.json'
    owners.write_text('{}', encoding='utf-8')
    pid = tmp_path / 'bu-store-a1b2c3d4.pid'
    pid.write_text('999999', encoding='utf-8')
    await kill_bh_daemons(lambda name: name.endswith('-a1b2c3d4'))
    assert not pid.exists()
    assert owners.exists()


async def test_stopping_an_agent_stops_its_worker_daemons_too(monkeypatch):
    names = ['acme-a1b2c3d4', 'acme-a1b2c3d4-w2', 'acme-ffffffff', 'acme-aux']
    stopped = []

    async def _kill(name_matches):
        stopped.extend(n for n in names if name_matches(n))

    monkeypatch.setattr('app.ai.claude_backend.kill_bh_daemons', _kill)
    session = AgentSession.__new__(AgentSession)
    session.task_id = 'a1b2c3d4-0000-4000-8000-000000000000'
    await session._cleanup_browser_daemons()
    assert stopped == ['acme-a1b2c3d4', 'acme-a1b2c3d4-w2']
