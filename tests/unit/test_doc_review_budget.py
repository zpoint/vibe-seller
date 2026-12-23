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
- the output contract is the CLI's ``--json-schema``: the review is
  read from the validated ``structured_output``, and an answer
  without one (a model that replied in prose) fails the call — prose
  is never scraped for a JSON object;
- the summary is readable markdown: the schema's pattern refuses a
  double-encoded one (literal backslash-n pairs, a trailing ``"}``),
  so the CLI re-prompts the model, and the script refuses it again
  rather than post it.
"""

import json
from pathlib import Path
import re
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
    assert json.loads(command[command.index('--json-schema') + 1]) == (
        doc_review.REVIEW_SCHEMA
    )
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


SUMMARY = (
    '### What changed\n'
    '- Adds a `widget` option to the settings API.\n'
    '- Updates `docs/api.md` with the new field.\n'
    '\n'
    '### Verdict\n'
    'Docs are adequate.'
)
REVIEW = {'summary': SUMMARY, 'comments': [], 'missing_docs': []}
#: The summary a model double-encoded: the markdown JSON-escaped inside
#: the string, with the object's own closing quote and brace left on
#: the end. GitHub shows it as one line of literal backslash-n's.
DOUBLE_ENCODED = json.dumps(SUMMARY)[1:-1] + '"}'


def test_run_claude_runs_confined_and_answers_the_structured_review(
    monkeypatch,
):
    run = _fake_run(
        json.dumps({
            'result': 'prose the review is never read from',
            'structured_output': REVIEW,
            'num_turns': 3,
        })
    )
    monkeypatch.setattr(doc_review.subprocess, 'run', run)
    assert doc_review.run_claude('prompt', REPO) == REVIEW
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


def test_an_answer_without_structured_output_fails_the_call(monkeypatch):
    # A model that answers in prose — even prose wrapping a JSON
    # object — gave no structured output: the call fails with the
    # CLI's own subtype, and the prose is never scraped.
    answer = {
        'subtype': 'error_max_structured_output_retries',
        'is_error': True,
        'result': 'The docs look fine.\n```json\n'
        + json.dumps(REVIEW)
        + '\n```',
    }
    monkeypatch.setattr(
        doc_review.subprocess, 'run', _fake_run(json.dumps(answer))
    )
    with pytest.raises(RuntimeError, match='no structured review') as exc:
        doc_review.call_llm_api('diff')
    assert 'error_max_structured_output_retries' in str(exc.value)


def test_call_llm_api_returns_the_structured_review(monkeypatch):
    monkeypatch.setattr(doc_review, 'run_claude', lambda prompt, root: REVIEW)
    assert doc_review.call_llm_api('diff') == REVIEW


def test_the_schema_is_what_main_reads():
    schema = doc_review.REVIEW_SCHEMA
    assert set(schema['required']) == {'summary', 'comments', 'missing_docs'}
    item = schema['properties']['comments']['items']
    assert set(item['required']) == {'file', 'line', 'body'}
    assert item['properties']['line']['type'] == 'integer'


def test_a_markdown_summary_is_accepted():
    assert doc_review.summary_problem(SUMMARY) is None
    assert re.search(doc_review.SUMMARY_PATTERN, SUMMARY)


@pytest.mark.parametrize(
    'summary',
    [
        DOUBLE_ENCODED,
        # escaped line breaks alone, no stray closing brace
        DOUBLE_ENCODED[:-2],
        # real line breaks, but the object's closing "} left on the end
        SUMMARY + '"}',
        # one line, no sections
        'The docs look fine.',
        None,
    ],
    ids=[
        'double-encoded',
        'escaped-breaks',
        'stray-brace',
        'no-sections',
        'none',
    ],
)
def test_an_unreadable_summary_is_refused(summary):
    assert doc_review.summary_problem(summary)
    if isinstance(summary, str):
        # The CLI applies the same pattern and re-prompts the model.
        assert not re.search(
            doc_review.REVIEW_SCHEMA['properties']['summary']['pattern'],
            summary,
        )


def test_an_unreadable_summary_fails_the_call(monkeypatch):
    review = dict(REVIEW, summary=DOUBLE_ENCODED)
    monkeypatch.setattr(
        doc_review.subprocess,
        'run',
        _fake_run(json.dumps({'structured_output': review})),
    )
    with pytest.raises(RuntimeError, match='unreadable summary'):
        doc_review.call_llm_api('diff')
