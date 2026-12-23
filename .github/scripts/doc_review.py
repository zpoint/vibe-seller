#!/usr/bin/env python3
"""
Documentation Review Script - drives Claude Code headless to review PR docs.
Posts line-by-line comments using GitHub's Pull Request Reviews API.

Until 2026-12-14 the model was GLM, called through the Anthropic SDK
with the repo's doc files inlined into one prompt (each cut at 8k
characters) and a max_tokens budget that had to cover GLM's thinking
as well as its answer. The review now runs as ONE headless
``claude -p`` call with ``Read``/``Grep``/``Glob`` as its only tools:
Claude Code reads the doc files itself, whole, so the 8k truncation
(and the thinking-budget arithmetic) is gone with the SDK call.

The job's shape follows the repo's own ``ai-integration.yml``: the
pinned claude CLI (``scripts/resolve_bundle_pins.py`` over the
``BUNDLE_CLAUDE_VERSION`` variable) and the provider-slot pattern for
credentials — the ``DOC_REVIEW_PROVIDERS`` variable names provider
presets, ``scripts/llm_provider_env.sh`` maps the job's
``LLM_SLOTn_*`` secrets onto provider-named variables, and this
script maps the FIRST named provider onto Claude Code's own
``ANTHROPIC_*`` environment. No provider name exists in the workflow
YAML.

The PR head is data, never code: CI checks out the default branch (the
trusted script) beside the PR head and passes the latter as ``--root``.
The claude process is confined so a PR cannot reach the job's secrets
even through Claude Code's own configuration surface: it runs
``--restricted`` (ignores user, project and local settings — a
PR-planted ``.claude/settings.json`` with hooks loads nothing), with
``--strict-mcp-config`` over an empty MCP config, ``--allowedTools
"Read Grep Glob"`` (no tool that runs code), a working directory that
is an empty scratch dir with the PR checkout reachable only through
``--add-dir`` (no ``CLAUDE.md`` of the PR loads as project memory),
and a fresh ``CLAUDE_CONFIG_DIR`` (no user config, no stored login —
the provider credentials arrive through the environment only).

What survived the model change, because it was never about the model:

- a comment is posted only on a line the diff actually shows on its
  RIGHT side (``review_comments``): GitHub refuses a whole review
  (422) when one comment points outside the diff, and the old
  position-counted comments landed a line low;
- a 406 from the diff API (a diff too large to generate) skips the
  review instead of failing it;
- a failed call is retried once, then raised — the job's semantics
  are unchanged.

The answer's shape is not asked for in prose and scraped out of free
text: ``--json-schema`` hands :data:`REVIEW_SCHEMA` to the CLI, which
validates the model's answer itself and returns it as
``structured_output``. An answer without it is a failed call, never
prose to search for a JSON object. The schema also holds the summary
to a readable shape (real line breaks, the two sections, no
JSON-escaped text inside the string), so the CLI re-prompts a model
that double-encodes it; the script checks the same pattern again
and fails the call rather than post an unreadable review.

Environment: ``DOC_REVIEW_PROVIDERS`` plus the provider's
``{NAME}_API_KEY`` / ``{NAME}_BASE_URL`` / ``{NAME}_MODEL``
``--root PATH`` reviews another checkout (CI: the script runs from the
default branch, the pull request is data it reads). ``--diff PATH``
reviews a diff from a file instead of the GitHub API (with
``GITHUB_TOKEN`` / ``PR_NUMBER`` unset, nothing is posted).
"""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

import requests

ROOT = Path(__file__).resolve().parents[2]

#: The repository variable (through the job's env) that names the
#: provider presets — the same value ``scripts/llm_provider_env.sh``
#: resolves. The review runs on the first named provider.
PROVIDERS_ENV = 'DOC_REVIEW_PROVIDERS'

#: One claude call, bounded: the job's ``timeout-minutes`` must stay
#: above this plus checkout, the CLI install and the review post.
CLAUDE_TIMEOUT_SECONDS = 600


@dataclass
class DiffHunk:
    """Represents a hunk in a diff."""

    file_path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list  # Each line is (line_type, content, position)
    # position is 1-indexed from the first @@ line in each file


@dataclass
class FileDiff:
    """Represents a complete file diff."""

    path: str
    hunks: list


def parse_diff(diff_text: str) -> list[FileDiff]:
    """
    Parse diff text into FileDiff objects with position mapping.
    Position counts from the first @@ line in each file (1-indexed).
    """
    files = []
    current_file = None
    current_hunk = None
    position = 0

    for line in diff_text.split('\n'):
        # New file diff
        if line.startswith('diff --git'):
            if current_file:
                files.append(current_file)
            current_file = None
            current_hunk = None

        # Extract file path
        elif line.startswith('+++ b/'):
            file_path = line[6:]  # Remove '+++ b/'
            current_file = FileDiff(path=file_path, hunks=[])
            position = 0

        # Hunk header
        elif line.startswith('@@') and current_file is not None:
            match = re.match(
                r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', line
            )
            if match:
                old_start = int(match.group(1))
                old_count = int(match.group(2)) if match.group(2) else 1
                new_start = int(match.group(3))
                new_count = int(match.group(4)) if match.group(4) else 1

                current_hunk = DiffHunk(
                    file_path=current_file.path,
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    lines=[],
                )
                current_file.hunks.append(current_hunk)
                position += 1
                current_hunk.lines.append(('header', line, position))

        # Diff content lines
        elif current_hunk is not None:
            position += 1
            if line.startswith('+'):
                current_hunk.lines.append(('addition', line, position))
            elif line.startswith('-'):
                current_hunk.lines.append(('deletion', line, position))
            elif line.startswith(' '):
                current_hunk.lines.append(('context', line, position))
            elif line.startswith('\\'):
                # "\ No newline at end of file" - doesn't count as a line
                position -= 1
            else:
                current_hunk.lines.append(('other', line, position))

    if current_file:
        files.append(current_file)

    return files


def build_line_to_position_map(
    files: list[FileDiff],
) -> dict[tuple[str, int], int]:
    """
    Build a mapping from (file_path, new_line_number) to position.
    Only lines that exist in the new file (RIGHT side) can receive comments.
    """
    line_map = {}

    for file_diff in files:
        for hunk in file_diff.hunks:
            new_line = hunk.new_start
            for line_type, content, position in hunk.lines:
                if line_type == 'header':
                    continue
                elif line_type == 'addition':
                    line_map[(file_diff.path, new_line)] = position
                    new_line += 1
                elif line_type == 'context':
                    line_map[(file_diff.path, new_line)] = position
                    new_line += 1
                elif line_type == 'deletion':
                    # Deletions don't have a line number in the new file
                    pass

    return line_map


SYSTEM_PROMPT = """\
You review PRs for missing or stale documentation.

You are given the PR diff. The repository at the diff's head is \
checked out at the path the user message names; read the doc files \
yourself, whole, with your read-only tools (Read, Grep, Glob) before \
judging them. Do NOT claim a file is missing if you can read it \
there. Only flag genuinely missing sections within files that are \
part of the diff.

## Documentation Structure

This project uses a layered documentation approach:

### Root-level files (always loaded by Claude Code):
- **CLAUDE.md** (<300 lines): Conventions, commands, code style, \
workflow recipes (Adding X), system prompts table, agent context \
injection table, testing commands. NO subsystem descriptions, \
NO architecture deep-dives.
- **README.md**: Project overview, quick start, prerequisites, \
tech stack, implementation status. NOT an API reference.
- **DESIGN.md**: Architecture overview, AI agent design, data \
model schemas, concurrency model. NO stale implementation \
phases or verification plans.

### docs/ directory (topic-specific deep-dives):
- **docs/tasks.md**: Task lifecycle, data persistence, status \
transitions, agent context injection, scheduled tasks.
- **docs/workspace.md**: Workspace assistant, knowledge system, \
skills system.
- **docs/subsystems.md**: Patrol, email, browser profiles, \
concurrency, Ziniao/WSL, CDP proxy.
- **docs/frontend.md**: React components, views, i18n, SSE.
- **docs/backend.md**: FastAPI modules, models, schemas, config.
- **docs/api.md**: All API routes by router.
- **docs/testing.md**: Test tiers, fixtures, FakeAgent.
- **docs/browser.md**: Browser backends, manager, CDP proxy.
- **docs/events.md**: SSE event bus, event types, business events.

## Review Rules

1. If a PR adds/changes a CODE feature (new module, new class, \
new function, changed behavior), check that the RELEVANT \
docs/ file is updated (not just CLAUDE.md or README.md).
2. If a PR adds a new API endpoint, flag if docs/api.md is not \
updated.
3. If a PR changes task status flow, flag if docs/tasks.md is not \
updated.
4. CLAUDE.md should NOT grow beyond 300 lines. If a PR adds \
subsystem details to CLAUDE.md, suggest moving to docs/.
5. Skip: self-documenting code, minor refactors, internal helpers. \
Skip files not touched by the PR.
6. Changes to agent system prompts (app/prompts/*.md) and \
generated workspace files (~/.vibe-seller/CLAUDE.md) are \
INTERNAL runtime behavior — they do NOT need developer \
documentation in CLAUDE.md or docs/. Only flag if the \
prompt change reflects a new developer-facing feature or API.

Return the review as your structured output: "summary", \
"comments" (each with the NEW-file "file", "line" and "body") and \
"missing_docs" (e.g. "docs/api.md: Add endpoint X").

The "summary" is the review's GitHub-flavored markdown, written \
exactly as GitHub should show it, with real line breaks. Lay it out \
as these two sections, in this order:

### What changed
- 2-4 bullets summarizing the doc-relevant changes in this PR.

### Verdict
One sentence: docs are adequate, or list what is missing/stale.

Do NOT write a wall of text. Keep it scannable.

Rules: line numbers from NEW file only. \
Empty comments if docs are adequate.
"""


#: A readable summary, as one JSON-schema ``pattern`` (the keyword every
#: validator and gateway knows): it opens a "### What changed" section
#: and has a "### Verdict" one after it, each heading on its own line —
#: so the text has real line breaks — and it holds neither a
#: two-character ``\n`` nor a closing ``"}`` at its end. Those two are
#: the marks of a value JSON-encoded a second time inside the string,
#: which GitHub renders as one line of literal ``\n``s ending in a
#: stray ``"}``.
SUMMARY_PATTERN = (
    r'^(?![\s\S]*\\n)(?![\s\S]*"\}\s*$)'
    r'\s*### What changed\n[\s\S]*\n### Verdict\n'
)

#: The review's output contract, enforced by the CLI (``--json-schema``)
#: rather than asked for in prose: ``main`` reads exactly these keys,
#: and the summary's pattern refuses an unreadable one, so the CLI
#: re-prompts the model instead of handing it back.
REVIEW_SCHEMA = {
    'type': 'object',
    'properties': {
        'summary': {
            'type': 'string',
            'description': (
                'GitHub markdown with real line breaks: a'
                ' "### What changed" section of bullets, then a'
                ' "### Verdict" section.'
            ),
            'pattern': SUMMARY_PATTERN,
        },
        'comments': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'file': {'type': 'string'},
                    'line': {'type': 'integer'},
                    'body': {'type': 'string'},
                },
                'required': ['file', 'line', 'body'],
                'additionalProperties': False,
            },
        },
        'missing_docs': {'type': 'array', 'items': {'type': 'string'}},
    },
    'required': ['summary', 'comments', 'missing_docs'],
    'additionalProperties': False,
}


def summary_problem(summary: object) -> str | None:
    """Why *summary* is not a readable review summary, or None.

    The same pattern :data:`REVIEW_SCHEMA` hands the CLI, checked
    again on the answer: a review is posted only when its summary
    renders, whatever the CLI validated.
    """
    if not isinstance(summary, str):
        return f'summary is {type(summary).__name__}, not text'
    if not re.search(SUMMARY_PATTERN, summary):
        return 'summary does not match SUMMARY_PATTERN'
    return None


def get_pr_diff(repo: str, pr_number: str, token: str) -> str:
    """Fetch PR diff from GitHub API.

    GitHub returns 406 Not Acceptable for the diff media type when the
    diff is too large to generate (very large PRs — e.g. an initial bulk
    sync). The doc-review bot is advisory, so treat that as "nothing to
    review" and skip rather than failing the whole check.
    """
    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3.diff',
    }
    diff_url = f'https://api.github.com/repos/{repo}/pulls/{pr_number}'

    response = requests.get(diff_url, headers=headers, timeout=30)
    if response.status_code == 406:
        print(
            'PR diff too large for the GitHub diff API (406) — '
            'skipping doc review.'
        )
        return ''
    response.raise_for_status()
    return response.text


def provider_env(env: dict[str, str]) -> dict[str, str]:
    """Map the first named provider's slot variables onto Claude Code's
    own ``ANTHROPIC_*`` environment.

    ``DOC_REVIEW_PROVIDERS`` holds the same comma-separated preset ids
    ``scripts/llm_provider_env.sh`` resolves; the job's export step has
    already written that provider's ``{NAME}_API_KEY`` /
    ``{NAME}_BASE_URL`` / ``{NAME}_MODEL`` into the environment. A
    provider with a ``BASE_URL`` is a gateway — its key travels as
    ``ANTHROPIC_AUTH_TOKEN`` (``Authorization: Bearer``, which the
    Anthropic-compatible gateways take); without one it is first-party
    Anthropic and travels as ``ANTHROPIC_API_KEY`` (``x-api-key``).
    Variables already in the environment win, so a local run's own
    ``ANTHROPIC_*`` is never overwritten; with the variable unset
    nothing maps at all.
    """
    raw = env.get(PROVIDERS_ENV, '')
    first = raw.split(',')[0].strip() if raw.strip() else ''
    if not first:
        return {}
    if not re.fullmatch(r'[a-z][a-z0-9_]*', first):
        raise SystemExit(
            f'{PROVIDERS_ENV} names {first!r}, not a lowercase preset id'
        )
    upper = first.upper()
    key = env.get(f'{upper}_API_KEY', '').strip()
    base = env.get(f'{upper}_BASE_URL', '').strip()
    model = env.get(f'{upper}_MODEL', '').strip()
    mapped: dict[str, str] = {}
    if key:
        mapped['ANTHROPIC_AUTH_TOKEN' if base else 'ANTHROPIC_API_KEY'] = key
    if base:
        mapped['ANTHROPIC_BASE_URL'] = base
    if model:
        # A Claude Code suffix such as "[1m]" is not part of the API's
        # name — a gateway rejects the suffixed id — so the model id
        # travels bare.
        mapped['ANTHROPIC_MODEL'] = re.sub(r'\[[^\]]*\]$', '', model)
    return mapped


def claude_command(root: Path, scratch: Path, system_file: Path) -> list[str]:
    """The headless claude invocation that reviews one checkout.

    Every flag is confinement: ``--restricted`` ignores user, project
    and local settings (a PR-planted settings file with hooks loads
    nothing) and drops the code-running tools; ``--strict-mcp-config``
    over an empty config means a PR-planted ``.mcp.json`` defines no
    servers; ``--allowedTools`` leaves read-only tools only; the
    working directory is an empty scratch dir with the checkout
    reachable solely through ``--add-dir``, so no ``CLAUDE.md`` of the
    PR loads as project memory. ``--json-schema`` is the output
    contract: the CLI validates the answer against
    :data:`REVIEW_SCHEMA` (retrying the model on a mismatch) and
    returns it as ``structured_output``. The settings file carries
    ``disableAllHooks`` as well — belt and braces under ``--settings``,
    which ``--restricted`` still honours.
    """
    binary = shutil.which('claude') or str(Path.home() / '.local/bin/claude')
    empty_mcp = scratch / 'mcp.json'
    empty_mcp.write_text('{"mcpServers": {}}\n', encoding='utf-8')
    settings = scratch / 'settings.json'
    settings.write_text('{"disableAllHooks": true}\n', encoding='utf-8')
    return [
        binary,
        '-p',
        '--output-format',
        'json',
        '--json-schema',
        json.dumps(REVIEW_SCHEMA),
        '--append-system-prompt-file',
        str(system_file),
        '--allowedTools',
        'Read',
        'Grep',
        'Glob',
        '--restricted',
        '--strict-mcp-config',
        '--mcp-config',
        str(empty_mcp),
        '--settings',
        str(settings),
        '--add-dir',
        str(root),
    ]


def run_claude(prompt: str, root: Path) -> dict:
    """One headless claude call over the *root* checkout; its review.

    The subprocess runs from an empty scratch directory with a fresh
    ``CLAUDE_CONFIG_DIR`` (no user config, no stored login — the
    credentials arrive through the environment), confined by
    :func:`claude_command`. ``--output-format json`` with
    ``--json-schema`` answers with one JSON object whose
    ``structured_output`` is the review, already validated against
    :data:`REVIEW_SCHEMA` by the CLI. A timeout, a non-zero exit or an
    answer without ``structured_output`` raises, and the caller
    retries once, then fails the job as before.
    """
    scratch = Path(tempfile.mkdtemp(prefix='doc-review-'))
    try:
        system_file = scratch / 'system.txt'
        system_file.write_text(SYSTEM_PROMPT, encoding='utf-8')
        command = claude_command(root, scratch, system_file)
        env = dict(os.environ)
        for name, value in provider_env(env).items():
            env.setdefault(name, value)
        # A gateway provider serves one model; claude's background
        # calls (titles, digests) would otherwise ask it for a claude
        # model id it does not know.
        if env.get('ANTHROPIC_MODEL'):
            env.setdefault('ANTHROPIC_SMALL_FAST_MODEL', env['ANTHROPIC_MODEL'])
        env['CLAUDE_CONFIG_DIR'] = str(scratch / 'claude-config')
        (scratch / 'claude-config').mkdir()
        (scratch / 'work').mkdir()
        print(f'claude: {shlex.join(command)}')
        try:
            done = subprocess.run(
                command,
                input=prompt,
                cwd=scratch / 'work',
                env=env,
                capture_output=True,
                text=True,
                timeout=CLAUDE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f'claude did not answer within {CLAUDE_TIMEOUT_SECONDS}s'
            ) from exc
        if done.returncode != 0:
            raise RuntimeError(
                f'claude exited {done.returncode}: '
                f'{done.stderr.strip()[-500:] or done.stdout.strip()[-500:]}'
            )
        try:
            answer = json.loads(done.stdout)
        except ValueError as exc:
            raise RuntimeError(
                f'claude answered no JSON: {done.stdout[:300]!r}'
            ) from exc
        review = answer.get('structured_output')
        if not isinstance(review, dict):
            # The CLI validates the answer against the schema itself
            # and leaves the field out when no valid answer came; the
            # prose in ``result`` is never parsed as a substitute.
            raise RuntimeError(
                'claude returned no structured review '
                f'(subtype={answer.get("subtype")!r}, '
                f'errors={answer.get("errors")!r}, '
                f'result={str(answer.get("result"))[:300]!r})'
            )
        problem = summary_problem(review.get('summary'))
        if problem:
            # An unreadable summary fails the call like a missing one:
            # it is retried, and never posted.
            raise RuntimeError(
                f'claude returned an unreadable summary ({problem}): '
                f'{str(review.get("summary"))[:300]!r}'
            )
        print(
            f'claude: {answer.get("num_turns", "?")} turns, '
            f'{len(review.get("comments", []))} comments'
        )
        return review
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def review_prompt(diff: str) -> str:
    """The one user message: the diff, and where the checkout is."""
    return (
        'Review the pull request below for documentation completeness.\n\n'
        '```diff\n'
        f'{diff}\n'
        '```\n\n'
        f'The repository at this diff’s head is checked out at:\n\n'
        f'    {ROOT}\n\n'
        'Read the doc files you need there with Read, Grep and Glob — '
        'the root-level files and the docs/ deep-dives the rules name, '
        'then return the review as your structured output.\n'
    )


def call_llm_api(diff: str) -> dict:
    """Run the review with claude; the schema-validated review object."""
    return run_claude(review_prompt(diff), ROOT)


def validate_comment(
    comment: dict, line_map: dict[tuple[str, int], int]
) -> tuple[int, str] | None:
    """
    Validate a comment and return (line, body) if valid: *line* is a
    new-file line the diff shows (added or context), so GitHub accepts
    a comment on it. Returns None for anything else.
    """
    file_path = comment.get('file')
    line = comment.get('line')
    body = comment.get('body')

    if not file_path or not line or not body:
        return None

    # Only a line the diff shows on the RIGHT side can take a comment.
    if (file_path, line) not in line_map:
        return None

    return (line, body.strip())


def review_comments(
    comments_data: list[dict], line_map: dict[tuple[str, int], int]
) -> list[dict]:
    """The review's inline comments in GitHub's format, by file line.

    Each one names its real line (``line`` + ``side: RIGHT``), never a
    diff ``position``: position counting (the first ``@@`` is position
    0, the line under it 1) was off by one here, so every comment
    landed a line low, and one on a file's last diff line pointed past
    the diff and GitHub refused the whole review (422). A comment on a
    line the diff does not show is skipped.
    """
    github_comments = []
    for comment in comments_data:
        result = validate_comment(comment, line_map)
        if result is None:
            print(f'Skipping unmappable comment: {comment}')
            continue
        line, body = result
        github_comments.append({
            'path': comment['file'],
            'line': line,
            'side': 'RIGHT',
            'body': body,
        })
    return github_comments


def create_pr_review(
    repo: str,
    pr_number: str,
    token: str,
    commit_sha: str,
    summary: str,
    comments: list[dict],
    missing_docs: list[str],
) -> None:
    """
    Create a formal PR review using GitHub's Reviews API.
    Posts line-by-line comments on specific lines.
    """
    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json',
    }

    # Build the review body
    body_parts = [
        '## 📚 Docs Reviewer Bot\n',
        summary,
    ]

    if missing_docs:
        body_parts.append('\n### Missing Documentation')
        for doc in missing_docs:
            body_parts.append(f'- [ ] {doc}')

    body_parts.append('\n---')

    review_body = '\n'.join(body_parts)

    # Prepare the review payload
    review_data = {
        'commit_id': commit_sha,
        'body': review_body,
        'event': 'COMMENT',
        'comments': comments,
    }

    review_url = (
        f'https://api.github.com/repos/{repo}/pulls/{pr_number}/reviews'
    )

    response = requests.post(
        review_url, headers=headers, json=review_data, timeout=30
    )
    response.raise_for_status()

    result = response.json()
    print(f'Created review: {result.get("html_url", "unknown")}')
    print(f'Posted {len(comments)} line-specific comments')


def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--diff',
        help="review this diff file instead of the GitHub API's",
    )
    parser.add_argument(
        '--root',
        help="review this checkout instead of the script's own repository"
        ' (CI: the script runs from the default branch, the pull request'
        ' is data it reads)',
    )
    args = parser.parse_args()
    if args.root:
        ROOT = Path(args.root).resolve()

    # Get GitHub configuration
    repo = os.environ.get('REPO', '')
    pr_number = os.environ.get('PR_NUMBER', '')
    token = os.environ.get('GITHUB_TOKEN', '')
    commit_sha = os.environ.get('COMMIT_SHA', '')

    # Get PR diff
    if args.diff:
        diff = Path(args.diff).read_text(encoding='utf-8')
    else:
        diff = get_pr_diff(repo, pr_number, token)

    if not diff.strip():
        print('No diff to review')
        return

    # Parse the diff to build line mapping
    print('Parsing diff...')
    files = parse_diff(diff)
    line_map = build_line_to_position_map(files)
    print(f'Found {len(files)} files with {len(line_map)} mappable lines')

    # Call the model
    max_retries = 2
    review_data = None
    for attempt in range(1, max_retries + 1):
        try:
            review_data = call_llm_api(diff)
            break
        except RuntimeError as e:
            print(f'Attempt {attempt}/{max_retries} failed: {e}')
            if attempt == max_retries:
                print('ERROR: All retries exhausted.')
                raise
            print('Retrying...')

    # Extract review components
    summary = review_data.get('summary', 'No summary provided')
    comments_data = review_data.get('comments', [])
    missing_docs = review_data.get('missing_docs', [])

    if not isinstance(comments_data, list):
        raise ValueError(
            f"Invalid 'comments' field in LLM response: expected list, got {type(comments_data)}"
        )

    if not isinstance(missing_docs, list):
        missing_docs = []

    print(f'LLM returned {len(comments_data)} comments to validate')

    # Validate and convert comments to GitHub format
    github_comments = review_comments(comments_data, line_map)

    if not (repo and pr_number and token and commit_sha):
        print(
            'GITHUB_TOKEN / PR_NUMBER / REPO / COMMIT_SHA not all set — '
            'not posting; the parsed review:'
        )
        print(json.dumps(review_data, indent=2, ensure_ascii=False))
        return

    # Create the PR review with line-by-line comments
    create_pr_review(
        repo=repo,
        pr_number=pr_number,
        token=token,
        commit_sha=commit_sha,
        summary=summary,
        comments=github_comments,
        missing_docs=missing_docs,
    )

    print('Doc review posted successfully')


if __name__ == '__main__':
    main()
