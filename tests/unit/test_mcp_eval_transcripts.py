"""Unit: the eval's client transcripts reach the CI artifact.

The mcp eval runs its client (Claude Code) with CLAUDE_CONFIG_DIR in a
sandbox temp dir; its session jsonl (thinking blocks included) lived
only there and died with the pytest tmp dir — absent from the
e2e-server-logs artifact. run_eval copies ``projects/**/*.jsonl`` into
``logs/agent-dumps/mcp-eval/<case>-<rep>/`` (under ``dump_root()``),
and never the config/auth files beside them (``mcp.json`` carries the
bearer token).
"""

from pathlib import Path

import pytest

from tests.e2e.mcp_eval import run_eval

pytestmark = [pytest.mark.unit]


def _sandbox(tmp_path: Path) -> tuple[Path, Path]:
    sandbox = tmp_path / 'vibe-eval-sandbox-abc'
    projects = (
        sandbox
        / 'claude-config'
        / 'projects'
        / '-tmp-vibe-eval-sandbox-abc-cwd'
    )
    projects.mkdir(parents=True)
    return sandbox, projects


def test_only_project_jsonl_transcripts_are_copied(tmp_path, monkeypatch):
    dumps = tmp_path / 'dumps'
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(dumps))
    sandbox, projects = _sandbox(tmp_path)
    (projects / 'session-abc.jsonl').write_text(
        '{"type":"assistant","thinking":"..."}\n', encoding='utf-8'
    )
    sub = projects / 'subagents'
    sub.mkdir()
    (sub / 'agent-1.jsonl').write_text('{}\n', encoding='utf-8')
    # Beside the transcripts: config/auth files and non-jsonl files.
    config = sandbox / 'claude-config'
    (config / 'mcp.json').write_text(
        '{"Authorization": "Bearer secret"}', encoding='utf-8'
    )
    (config / '.credentials.json').write_text(
        '{"key": "secret"}', encoding='utf-8'
    )
    (config / 'settings.json').write_text('{}', encoding='utf-8')
    (projects / 'notes.txt').write_text('not a transcript', encoding='utf-8')

    copied = run_eval._dump_client_transcripts(sandbox, 'C2', 1)

    dest = dumps / 'mcp-eval' / 'C2-1'
    rel = Path('projects') / '-tmp-vibe-eval-sandbox-abc-cwd'
    assert (dest / rel / 'session-abc.jsonl').is_file()
    assert (dest / rel / 'subagents' / 'agent-1.jsonl').is_file()
    assert sorted(p.name for p in dest.rglob('*') if p.is_file()) == [
        'agent-1.jsonl',
        'session-abc.jsonl',
    ]
    assert sorted(p.name for p in copied) == [
        'agent-1.jsonl',
        'session-abc.jsonl',
    ]
    copied_text = ''.join(
        p.read_text(encoding='utf-8') for p in dest.rglob('*') if p.is_file()
    )
    assert 'secret' not in copied_text


def test_an_oversized_transcript_is_skipped_with_a_note(tmp_path, monkeypatch):
    dumps = tmp_path / 'dumps'
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(dumps))
    monkeypatch.setattr(run_eval, 'TRANSCRIPT_DUMP_MAX_BYTES', 10)
    sandbox, projects = _sandbox(tmp_path)
    (projects / 'a-small.jsonl').write_text('1234', encoding='utf-8')
    (projects / 'b-big.jsonl').write_text('x' * 20, encoding='utf-8')

    copied = run_eval._dump_client_transcripts(sandbox, 'C2', 2)

    dest = dumps / 'mcp-eval' / 'C2-2'
    rel = Path('projects') / '-tmp-vibe-eval-sandbox-abc-cwd'
    assert [p.name for p in copied] == ['a-small.jsonl']
    assert (dest / rel / 'a-small.jsonl').is_file()
    assert not (dest / rel / 'b-big.jsonl').exists()
    note = (dest / 'skipped-large.txt').read_text(encoding='utf-8')
    assert 'b-big.jsonl' in note
    assert '20 bytes' in note


def test_no_transcripts_copies_nothing(tmp_path, monkeypatch):
    dumps = tmp_path / 'dumps'
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(dumps))
    sandbox = tmp_path / 'empty-sandbox'
    sandbox.mkdir()
    assert run_eval._dump_client_transcripts(sandbox, 'C2', 1) == []
    assert not dumps.exists()
