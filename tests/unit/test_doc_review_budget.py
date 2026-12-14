"""The doc-review call is one headless claude run, confined and bounded.

Until 2026-12-14 the model was GLM through the Anthropic SDK, and
GLM's thinking was billed against ``max_tokens``: at the old 4096
budget the thinking alone filled it on docs-heavy PRs and doc-review
failed on every large PR with "no text block". The review now drives
Claude Code headless (``claude -p``) — the model manages its own
output — so what these tests pin instead is what must hold for ANY
model behind the CLI:

- the call is bounded (CLAUDE_TIMEOUT_SECONDS, inside the job's
  ``timeout-minutes``) and a timeout, a non-zero exit or an
  unparseable answer raises (the job's retry-then-fail semantics are
  unchanged);
- the claude process is confined to the review's data: read-only
  tools, ``--restricted`` settings, an empty MCP config, a scratch
  working directory with the checkout reachable only through
  ``--add-dir``, a fresh ``CLAUDE_CONFIG_DIR``;
- the provider comes from the ``DOC_REVIEW_PROVIDERS`` slot mapping:
  a gateway key travels as ``ANTHROPIC_AUTH_TOKEN``, a first-party key
  as ``ANTHROPIC_API_KEY``, and a Claude Code ``[1m]`` model suffix
  travels bare;
- the answer still parses defensively (fenced JSON, embedded JSON).
"""

import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / '.github' / 'scripts')
)
import doc_review  # noqa: E402  pylint: disable=wrong-import-position

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / '.github' / 'workflows' / 'doc-check.yml'


def test_the_claude_call_is_bounded_inside_the_job():
    job = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))['jobs'][
        'doc-review'
    ]
    assert job['timeout-minutes'] * 60 > doc_review.CLAUDE_TIMEOUT_SECONDS + 240


def test_the_claude_command_is_confined(tmp_path):
    (tmp_path / 'system.txt').write_text('rules', encoding='utf-8')
    command = doc_review.claude_command(REPO, tmp_path, tmp_path / 'system.txt')
    for flag in (
        '-p',
        '--output-format',
        '--restricted',
        '--strict-mcp-config',
        '--append-system-prompt-file',
    ):
        assert flag in command, flag
    tools = command[command.index('--allowedTools') + 1 :][:3]
    assert tools == ['Read', 'Grep', 'Glob']
    assert command[command.index('--add-dir') + 1] == str(REPO)
    assert json.loads(
        Path(command[command.index('--mcp-config') + 1]).read_text(
            encoding='utf-8'
        )
    ) == {'mcpServers': {}}
    assert (
        json.loads(
            Path(command[command.index('--settings') + 1]).read_text(
                encoding='utf-8'
            )
        ).get('disableAllHooks')
        is True
    )


def _fake_run(stdout: str, returncode: int = 0):
    def run(command, **kwargs):
        run.seen = kwargs  # type: ignore[attr-defined]
        return subprocess.CompletedProcess(
            command, returncode, stdout=stdout, stderr=''
        )

    return run


def test_run_claude_runs_confined_and_answers_the_result(monkeypatch):
    run = _fake_run(json.dumps({'result': '{"summary": "ok"}', 'num_turns': 3}))
    monkeypatch.setattr(doc_review.subprocess, 'run', run)
    assert doc_review.run_claude('prompt', REPO) == '{"summary": "ok"}'
    assert Path(run.seen['cwd']).name == 'work'  # type: ignore[index]
    assert run.seen['cwd'] != str(REPO)  # type: ignore[index]
    assert 'CLAUDE_CONFIG_DIR' in run.seen['env']  # type: ignore[index]
    assert run.seen['timeout'] == doc_review.CLAUDE_TIMEOUT_SECONDS  # type: ignore[index]


def test_run_claude_failures_raise(monkeypatch):
    monkeypatch.setattr(doc_review.subprocess, 'run', _fake_run('', 1))
    with pytest.raises(RuntimeError):
        doc_review.run_claude('prompt', REPO)
    monkeypatch.setattr(
        doc_review.subprocess, 'run', _fake_run('not json at all')
    )
    with pytest.raises(RuntimeError):
        doc_review.run_claude('prompt', REPO)
    monkeypatch.setattr(
        doc_review.subprocess, 'run', _fake_run(json.dumps({'x': 1}))
    )
    with pytest.raises(RuntimeError):
        doc_review.run_claude('prompt', REPO)

    def hang(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(doc_review.subprocess, 'run', hang)
    with pytest.raises(RuntimeError):
        doc_review.run_claude('prompt', REPO)


def test_a_gateway_provider_maps_onto_claudes_own_env():
    env = {
        doc_review.PROVIDERS_ENV: 'glm',
        'GLM_API_KEY': 'k',
        'GLM_BASE_URL': 'https://example',
        'GLM_MODEL': 'glm-5.3[1m]',
    }
    assert doc_review.provider_env(env) == {
        'ANTHROPIC_AUTH_TOKEN': 'k',
        'ANTHROPIC_BASE_URL': 'https://example',
        'ANTHROPIC_MODEL': 'glm-5.3',
    }


def test_a_first_party_provider_maps_onto_the_api_key():
    assert doc_review.provider_env({
        doc_review.PROVIDERS_ENV: 'anthropic',
        'ANTHROPIC_API_KEY': 'k',
    }) == {'ANTHROPIC_API_KEY': 'k'}


def test_no_named_provider_maps_nothing():
    assert doc_review.provider_env({}) == {}
    with pytest.raises(SystemExit):
        doc_review.provider_env({doc_review.PROVIDERS_ENV: 'Not-A-Preset'})


def test_call_llm_api_parses_the_claude_answer(monkeypatch):
    monkeypatch.setattr(
        doc_review,
        'run_claude',
        lambda prompt, root: (
            'Sure!\n```json\n{"summary": "docs ok", "comments": [], '
            '"missing_docs": []}\n```'
        ),
    )
    result = doc_review.call_llm_api('diff')
    assert result['summary'] == 'docs ok'
    assert result['comments'] == []


def test_a_narrated_answer_still_parses(monkeypatch):
    # A model that prose-narrates around its JSON — an example schema
    # with unquoted keys first, the real answer fenced at the end —
    # must not break the parse: the last balanced object wins.
    monkeypatch.setattr(
        doc_review,
        'run_claude',
        lambda prompt, root: (
            'The shape is {"summary": ...}\n'
            'or written loosely {summary: ...} — my answer:\n'
            '```json\n'
            '{"summary": "docs ok", "comments": [], "missing_docs": []}\n'
            '```'
        ),
    )
    result = doc_review.call_llm_api('diff')
    assert result['summary'] == 'docs ok'
    assert result['comments'] == []
