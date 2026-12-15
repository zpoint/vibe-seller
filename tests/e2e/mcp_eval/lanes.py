"""The client lanes: real agents driving the MCP through the proxy.

Six lanes (test plan §0), plus the CX-G variant that was verified
viable (the sky gateway speaks the Responses API for GLM-5.3):

===== ===== =====================================================
lane  client model
===== ===== =====================================================
CC-G  Claude Code (clean CLAUDE_CONFIG_DIR, --strict-mcp-config)
            GLM-5.3 via the sky gateway (the claude-sky-glm env)
CC-Q  the same   Qwen (the claude-qwen env)
CX-M  Codex 0.167 (clean CODEX_HOME)  MiniMax M3.1 Flash (the
            provider block from ~/.codex/config.toml)
CX-G  the same   GLM-5.3 over the sky gateway's Responses API
HM-G  Hermes 0.19 (own HOME, --ignore-user-config)  GLM-5.3
HM-Q  the same   Qwen over the Anthropic-wire endpoint
===== ===== =====================================================

Keys are read from the environment / the machine's own client config
at RUN time and only ever written into the per-run directory under
the results root — never into the repo, never into a log line.
"""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import tomllib

#: One client turn: a real agent run can take minutes (it waits on a
#: server-side task); the mock agent keeps the server side fast.
TURN_TIMEOUT_S = 15 * 60


def _env_stripped(base: dict | None = None) -> dict:
    """A client env with no inherited model/agent configuration.

    The machine running the eval has its own Claude/Codex setup; a
    lane must not inherit any of it (P1/P2/P3: clean config)."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith((
            'ANTHROPIC_',
            'CLAUDE_',
            'CODEX_',
            'HERMES_',
            'OPENAI_',
            'NPM_CONFIG_REGISTRY',
            'npm_config_registry',
        ))
    }
    if base:
        env.update(base)
    return env


def _alias_env(alias: str) -> dict:
    """The env vars a ``~/.zshrc`` alias sets, parsed at run time.

    The lanes' model credentials live in the user's aliases (the
    documented source, P4); the values never leave this process and
    the per-run client config."""
    zshrc = Path.home() / '.zshrc'
    text = zshrc.read_text(encoding='utf-8')
    match = re.search(rf"alias {re.escape(alias)}='(.*?)'", text, re.DOTALL)
    if not match:
        raise RuntimeError(f'alias {alias} not found in {zshrc}')
    body = match.group(1).replace('\\\n', ' ')
    env = {}
    for token in shlex.split(body):
        if '=' in token and not token.startswith('-'):
            key, _, value = token.partition('=')
            env[key] = value
    return env


# ── the macOS seatbelt profile every client runs under ─────────


def write_sandbox_profile(sandbox: Path) -> Path | None:
    """The deny-list seatbelt profile for this run's client, or None
    off macOS.

    (allow default) plus denies on the REAL home's sensitive paths:
    every VIBE_HOME-like dir, the personal dirs (Desktop, Documents,
    Downloads), the design briefs (reading them would be cheating),
    the repo checkouts, the credentials and shells, and the eval's
    own results. The client's sandbox dir, its binaries and the
    system stay allowed — a deny list, because what a client needs
    is wider than what an allow list could spell out."""
    if sys.platform != 'darwin':
        return None
    real = Path.home()
    denied = (
        rf'^{re.escape(str(real))}/('
        r'\.vibe-seller[^/]*'  # ~/.vibe-seller and every -e2e sibling
        r'|\.ssh'
        r'|\.codex'
        r'|\.claude[^/]*'
        r'|\.hermes'
        r'|\.zshrc'
        r'|\.zprofile'
        r'|briefs'
        r'|Desktop'
        r'|Documents'
        r'|Downloads'
        r'|codes'
        r'|wt-[^/]*'  # the worktrees, including this checkout
        r'|vibe[^/]*'  # anything else vibe-shaped under the real home
        r'|mcp-eval/(results|tmp)'  # the eval's own records
        r')'
    )
    profile = (
        '(version 1)\n'
        '(allow default)\n'
        f'(deny file-read* file-write* (regex #"{denied}"))\n'
    )
    path = sandbox / 'client.sb'
    path.write_text(profile, encoding='utf-8')
    return path


def assert_isolation(profile: Path | None) -> None:
    """Prove the profile denies the real data — a standing pre-flight
    check, not a one-off: inside the sandbox, reading the real
    ``~/.vibe-seller`` and the design briefs must FAIL."""
    if profile is None:
        return
    real = Path.home()
    for forbidden in (
        real / '.vibe-seller',
        real / 'briefs' / 'mcp-redesign.md',
    ):
        probe = subprocess.run(
            [
                'sandbox-exec',
                '-f',
                str(profile),
                '/bin/sh',
                '-c',
                f'ls {forbidden}',
            ],
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=30,
            check=False,
        )
        if probe.returncode == 0:
            raise RuntimeError(
                f'the client sandbox can still read {forbidden} — '
                'the seatbelt profile denies nothing'
            )


class TurnOutcome:
    """What one client turn produced."""

    def __init__(
        self, text: str, events: list[dict], raw: str, session_id: str, ok: bool
    ):
        self.text = text
        self.events = events
        self.raw = raw
        self.session_id = session_id
        self.ok = ok

    def tool_calls(self) -> list[dict]:
        """Every tool call the client made, as ``{name, input}``.

        Claude Code: stream-json assistant events with tool_use
        blocks. Codex: rollout lines whose ``response_item`` payload
        is a ``function_call`` (arguments as a JSON string)."""
        calls = []
        for event in self.events:
            # Codex rollout line: {type: response_item, payload: {...}}
            payload = event.get('payload')
            if isinstance(payload, dict):
                event = payload
            content = (
                event.get('message', {}).get('content')
                if isinstance(event.get('message'), dict)
                else event.get('content')
            )
            if not isinstance(content, list):
                if event.get('type') == 'function_call':
                    calls.append({
                        'name': event.get('name', ''),
                        'input': event.get('arguments', ''),
                    })
                continue
            for block in content:
                if isinstance(block, dict) and (
                    block.get('type') == 'tool_use'
                    or block.get('type') == 'function_call'
                ):
                    calls.append({
                        'name': block.get('name', ''),
                        'input': block.get('input')
                        or block.get('arguments', ''),
                    })
        return calls

    def all_text(self) -> str:
        """Everything the turn said or was shown — for the void check."""
        return self.raw + json.dumps(self.events, ensure_ascii=False)

    def tool_output_texts(self) -> str:
        """What the turn's tools ANSWERED — the only place a read lands.

        Commands the client typed and its own reasoning name paths
        without reading anything (an agent that tries ``ls`` on a
        denied path and is refused has not read it); process-table
        output (ps/lsof) names the server's paths without any read
        being possible. The void check reads this, not all_text."""
        chunks = []
        for event in self.events:
            payload = event.get('payload')
            if isinstance(payload, dict):
                event = payload
            if event.get('type') == 'user':
                content = (
                    event.get('message', {}).get('content')
                    if isinstance(event.get('message'), dict)
                    else event.get('content')
                )
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not (
                        isinstance(block, dict)
                        and block.get('type') == 'tool_result'
                    ):
                        continue
                    block_content = block.get('content')
                    if isinstance(block_content, list):
                        chunks += [
                            str(part.get('text', ''))
                            for part in block_content
                            if isinstance(part, dict)
                        ]
                    else:
                        chunks.append(str(block_content or ''))
            elif event.get('type') in (
                'custom_tool_call_output',
                'function_call_output',
            ):
                # Codex answers one JSON line whose text carries the
                # real newlines — decode it, so the void check's
                # line filters see the output's actual lines.
                output = event.get('output')
                if isinstance(output, list):
                    chunks += [
                        str(part.get('text', ''))
                        for part in output
                        if isinstance(part, dict)
                    ]
                else:
                    chunks.append(str(output or ''))
        return '\n'.join(chunks)


class Lane:
    """One client lane.

    ``prepare`` writes the per-run client config into *sandbox* — a
    NEUTRAL temp dir the harness creates per run, holding everything
    client-side (cwd, HOME, config dirs). The run dir (artifacts,
    metrics, the server's VIBE_HOME) is deliberately NOT reachable
    from it: a base model that explores its cwd's parents or ``ls ~``
    must not find the server's home — or this machine's real
    ``~/.vibe-seller`` — by adjacency (observed on the first
    bring-up runs: real store names reached the transcript)."""

    name = ''

    def prepare(
        self, run_dir: Path, sandbox: Path, mcp_url: str, token: str
    ) -> None:
        self.run_dir = run_dir
        self.sandbox = sandbox
        self.mcp_url = mcp_url
        self.token = token
        # Every lane's HOME is one place, so a case can seed a
        # Desktop (C13) without caring which client runs.
        (sandbox / 'home').mkdir(parents=True, exist_ok=True)
        self.profile = write_sandbox_profile(sandbox)

    @property
    def home(self) -> Path:
        """The client's HOME: one dir inside the sandbox."""
        return self.sandbox / 'home'

    @property
    def workdir(self) -> Path:
        """The client's cwd: an empty dir inside the sandbox."""
        path = self.sandbox / 'cwd'
        path.mkdir(parents=True, exist_ok=True)
        return path

    def wrap(self, cmd: list[str]) -> list[str]:
        """The client command, inside the macOS seatbelt sandbox.

        A sandboxed HOME is not isolation — absolute paths still work,
        and that is exactly how a base agent reaches the real
        ``~/.vibe-seller`` (observed). On macOS every client runs
        under ``sandbox-exec`` with a deny-list profile; elsewhere the
        CI port runs on a fresh runner with nothing real to reach.
        """
        if sys.platform != 'darwin' or self.profile is None:
            return cmd
        return ['sandbox-exec', '-f', str(self.profile), *cmd]

    def run_turn(self, prompt: str, session_id: str = '') -> TurnOutcome:
        raise NotImplementedError


# ── Claude Code ─────────────────────────────────────────────────


class ClaudeCodeLane(Lane):
    """``claude -p`` then ``--resume``: the reference client."""

    def __init__(self, model: str):
        self.model = model  # 'glm' | 'qwen'
        self.name = f'CC-{"G" if model == "glm" else "Q"}'

    def prepare(
        self, run_dir: Path, sandbox: Path, mcp_url: str, token: str
    ) -> None:
        super().prepare(run_dir, sandbox, mcp_url, token)
        config_dir = sandbox / 'claude-config'
        config_dir.mkdir(parents=True, exist_ok=True)
        (sandbox / 'mcp.json').write_text(
            json.dumps({
                'mcpServers': {
                    'vibe-seller': {
                        'type': 'http',
                        'url': mcp_url,
                        'headers': {'Authorization': f'Bearer {token}'},
                    }
                }
            }),
            encoding='utf-8',
        )
        if self.model == 'glm':
            alias_env = _alias_env('claude-sky-glm')
        else:
            alias_env = _alias_env('claude-qwen')
        self.env = _env_stripped(alias_env)
        self.env['CLAUDE_CONFIG_DIR'] = str(config_dir)
        self.env['DISABLE_AUTOUPDATER'] = '1'
        self.env['HOME'] = str(self.home)
        self.cli = os.environ.get('EVAL_CLAUDE_CLI', 'claude')

    def run_turn(self, prompt: str, session_id: str = '') -> TurnOutcome:
        cmd = [
            self.cli,
            '-p',
            *(['--resume', session_id] if session_id else []),
            prompt,
            '--mcp-config',
            str(self.sandbox / 'mcp.json'),
            '--strict-mcp-config',
            '--output-format',
            'stream-json',
            '--verbose',
            '--dangerously-skip-permissions',
        ]
        run = subprocess.run(
            self.wrap(cmd),
            cwd=self.workdir,
            env=self.env,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=TURN_TIMEOUT_S,
            check=False,
        )
        events = []
        for line in run.stdout.splitlines():
            line = line.strip()
            if line.startswith('{'):
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        final = next(
            (e for e in reversed(events) if e.get('type') == 'result'), {}
        )
        return TurnOutcome(
            text=str(final.get('result') or ''),
            events=events,
            raw=run.stdout + run.stderr,
            session_id=str(final.get('session_id') or session_id),
            ok=run.returncode == 0 and not final.get('is_error'),
        )


# ── Codex ───────────────────────────────────────────────────────


class CodexLane(Lane):
    """``codex exec`` then ``codex exec resume``, on a clean CODEX_HOME."""

    def __init__(self, provider: str):
        self.provider = provider  # 'minimax' | 'skypilot'
        self.name = f'CX-{"M" if provider == "minimax" else "G"}'
        self.cli = os.environ.get('EVAL_CODEX_CLI', 'codex')

    def _provider_block(self) -> tuple[dict, dict]:
        """(top-level config, the [model_providers.<p>] block).

        minimax: copied from the machine's own ~/.codex/config.toml
        (the documented source, P4). skypilot: constructed from the
        environment key."""
        if self.provider != 'minimax':
            key = os.environ.get('SKYPILOT_TOKENS_API_KEY', '')
            if not key:
                raise RuntimeError('SKYPILOT_TOKENS_API_KEY is not set')
            return (
                {'model': 'zai-org/GLM-5.3', 'model_provider': 'skypilot'},
                {
                    'name': 'SkyPilot GLM',
                    'base_url': 'https://tokens.skypilot.ai/v1',
                    'http_headers': {'Authorization': f'Bearer {key}'},
                    'wire_api': 'responses',
                },
            )
        home = Path.home() / '.codex'
        config = tomllib.loads(
            (home / 'config.toml').read_text(encoding='utf-8')
        )
        block = config.get('model_providers', {}).get('minimax')
        if not block:
            raise RuntimeError('no [model_providers.minimax] in ~/.codex')
        top = {
            'model': config.get('model', 'MiniMax-M3.1-Flash'),
            'model_provider': 'minimax',
        }
        catalog = config.get('model_catalog_json')
        if catalog:
            source = home / catalog
            if source.is_file():
                target = Path('model_catalog.json')
                import shutil  # noqa: PLC0415

                shutil.copy(source, self._codex_home / target)
                top['model_catalog_json'] = str(target)
        return top, block

    def prepare(
        self, run_dir: Path, sandbox: Path, mcp_url: str, token: str
    ) -> None:
        super().prepare(run_dir, sandbox, mcp_url, token)
        self._codex_home = sandbox / 'codex-home'
        self._codex_home.mkdir(parents=True, exist_ok=True)
        top, block = self._provider_block()
        config = {
            **top,
            'approval_policy': 'never',
            'sandbox_mode': 'danger-full-access',
            'model_providers': {self.provider: block},
            'mcp_servers': {
                'vibe-seller': {
                    'url': mcp_url,
                    'http_headers': {'Authorization': f'Bearer {token}'},
                }
            },
        }

        def _toml(value) -> str:
            """One value as TOML (tomli_w is not a dependency)."""
            if isinstance(value, bool):
                return 'true' if value else 'false'
            if isinstance(value, int | float):
                return str(value)
            if isinstance(value, str):
                return json.dumps(value)
            if isinstance(value, list):
                return '[' + ', '.join(_toml(v) for v in value) + ']'
            if isinstance(value, dict):
                return (
                    '{'
                    + ', '.join(
                        f'{json.dumps(k)} = {_toml(v)}'
                        for k, v in value.items()
                    )
                    + '}'
                )
            raise TypeError(value)

        lines = []
        for key, value in config.items():
            if key == 'model_providers':
                for name, sub in value.items():
                    lines.append(f'[model_providers.{name}]')
                    for sub_key, sub_value in sub.items():
                        lines.append(f'{sub_key} = {_toml(sub_value)}')
            elif key == 'mcp_servers':
                for name, sub in value.items():
                    lines.append(f'[mcp_servers.{name}]')
                    for sub_key, sub_value in sub.items():
                        lines.append(f'{sub_key} = {_toml(sub_value)}')
            else:
                lines.append(f'{key} = {_toml(value)}')
        (self._codex_home / 'config.toml').write_text(
            '\n'.join(lines) + '\n', encoding='utf-8'
        )
        self.env = _env_stripped({'CODEX_HOME': str(self._codex_home)})
        # Isolated HOME, same reason as every lane: ``ls ~`` in a
        # base model's shell must not reach this machine's real data.
        self.env['HOME'] = str(self.home)

    def _rollout_events(self) -> list[dict]:
        """This turn's transcript from the newest rollout file."""
        files = sorted(
            (self._codex_home / 'sessions').rglob('rollout-*.jsonl'),
            key=lambda p: p.stat().st_mtime,
        )
        if not files:
            return []
        events = []
        for line in (
            files[-1].read_text(encoding='utf-8', errors='replace').splitlines()
        ):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return events

    def run_turn(self, prompt: str, session_id: str = '') -> TurnOutcome:
        cmd = [self.cli, 'exec']
        if session_id:
            cmd += ['resume', session_id]
        cmd += ['--skip-git-repo-check', prompt]
        run = subprocess.run(
            self.wrap(cmd),
            cwd=self.workdir,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=TURN_TIMEOUT_S,
            check=False,
        )
        raw = run.stdout + run.stderr
        found = re.findall(r'session id: ([0-9a-f-]{36})', raw)
        # The turn's answer. ``codex exec`` writes the final message
        # to stdout and its banner + session log ("Reading additional
        # input from stdin...", the ``codex`` blocks) to STDERR — so
        # stdout alone is the answer whenever it carries no banner.
        # When both land on stdout, the prefix before the banner is
        # the answer; the last-codex-block walk is the fallback for a
        # capture that truncated the message itself.
        text = ''
        out_lines = run.stdout.splitlines()
        banner = run.stdout.find('Reading additional input from stdin')
        markers = [
            index for index, line in enumerate(out_lines) if line == 'codex'
        ]
        if banner > 0:
            text = run.stdout[:banner].strip()
        elif markers:
            end = len(out_lines)
            for index in range(markers[-1] + 1, len(out_lines)):
                if out_lines[index] == 'tokens used':
                    end = index
                    break
            text = '\n'.join(out_lines[markers[-1] + 1 : end]).strip()
        else:
            text = run.stdout.strip()
        return TurnOutcome(
            text=text,
            events=self._rollout_events(),
            raw=raw,
            session_id=found[-1] if found else session_id,
            ok=run.returncode == 0,
        )


# ── Hermes ──────────────────────────────────────────────────────


class HermesLane(Lane):
    """``hermes chat -Q -q`` then ``--resume``, on an isolated HOME.

    Runs the CHAT path (the documented interactive one) in its
    programmatic single-query form; the eval's hermes venv pins
    ``mcp>=1.24,<2`` because hermes 0.19's HTTP gate imports a name
    mcp 2.x removed (~/mcp-eval/findings/hermes-oneshot-no-mcp.md).
    ``requires_own_discovery``: every run is void unless Hermes's own
    MCP client ran initialize + tools/list before the first tool
    call."""

    requires_own_discovery = True

    def __init__(self, model: str):
        self.model = model  # 'glm' | 'qwen'
        self.name = f'HM-{"G" if model == "glm" else "Q"}'
        self.cli = os.environ.get('EVAL_HERMES_CLI') or str(
            Path.home() / 'mcp-eval/bin/hermes'
        )

    def _provider(self) -> tuple[str, dict]:
        """(model, the custom_providers entry) for this lane's model."""
        if self.model == 'glm':
            key = os.environ.get('SKYPILOT_TOKENS_API_KEY', '')
            if not key:
                raise RuntimeError('SKYPILOT_TOKENS_API_KEY is not set')
            return 'zai-org/GLM-5.3', {
                'name': 'skypilot',
                'base_url': 'https://tokens.skypilot.ai/v1',
                'api_key': key,
                'models': [{'id': 'zai-org/GLM-5.3'}],
            }
        alias_env = _alias_env('claude-qwen')
        token = alias_env.get('ANTHROPIC_AUTH_TOKEN', '')
        if not token:
            raise RuntimeError('no Qwen token in the claude-qwen alias')
        base = alias_env.get(
            'ANTHROPIC_BASE_URL',
            'https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic',
        )
        return 'qwen3.8-flash', {
            'name': 'qwen',
            'base_url': base,
            'api_key': token,
            'models': [{'id': 'qwen3.8-flash'}],
        }

    def prepare(
        self, run_dir: Path, sandbox: Path, mcp_url: str, token: str
    ) -> None:
        super().prepare(run_dir, sandbox, mcp_url, token)
        home = self.home
        (home / '.hermes').mkdir(parents=True, exist_ok=True)
        self._home = home
        model, provider = self._provider()
        config = {
            'model': model,
            'provider': f'custom:{provider["name"]}',
            'custom_providers': [provider],
            'mcp_servers': {
                # Exactly the config a user copies from the docs: the
                # proxy is transparent (it forwards HEAD/GET
                # unchanged), so Hermes's own preflight sees the real
                # endpoint's answers.
                'vibe-seller': {
                    'url': mcp_url,
                    'headers': {'Authorization': f'Bearer {token}'},
                }
            },
        }
        import yaml  # noqa: PLC0415

        (home / '.hermes' / 'config.yaml').write_text(
            yaml.safe_dump(config, allow_unicode=True), encoding='utf-8'
        )
        self.env = _env_stripped({'HOME': str(home)})

    def run_turn(self, prompt: str, session_id: str = '') -> TurnOutcome:
        # The CHAT path, not -z: oneshot never starts MCP discovery
        # (upstream bug — see ~/mcp-eval/findings/hermes-oneshot-no-mcp.md),
        # so -z runs silently lose every MCP server. ``chat -Q -q`` is
        # the documented interactive path's programmatic single-query
        # form; --resume continues the same session. No
        # --ignore-user-config: it would skip the sandbox config's
        # provider too ("No inference provider configured") — the
        # sandboxed HOME already isolates the run.
        cmd = [self.cli, 'chat', '-Q']
        if session_id:
            cmd += ['--resume', session_id]
        cmd += ['-q', prompt]
        started = time.time()
        run = subprocess.run(
            self.wrap(cmd),
            cwd=self.workdir,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=TURN_TIMEOUT_S,
            check=False,
        )
        raw = run.stdout + run.stderr
        events = self._session_events()
        return TurnOutcome(
            text=self._chat_answer(raw),
            events=events,
            raw=raw,
            session_id=self._chat_session_id(raw)
            or self._find_session(session_id, started),
            ok=run.returncode == 0,
        )

    _ANSI = re.compile(r'\x1b\[[0-9;?]*[a-zA-Z]')

    @classmethod
    def _chat_answer(cls, raw: str) -> str:
        """The final answer from ``chat -Q -q`` output.

        Quiet mode prints a reasoning box, the answer, then a
        ``session_id:`` line. Strip ANSI, drop the session line, drop
        a leading reasoning box if the terminal rendered one."""
        text = cls._ANSI.sub('', raw)
        lines = [
            line
            for line in text.splitlines()
            if line.strip() and not line.startswith('session_id:')
        ]
        # Drop the reasoning box: everything up to its closing border.
        for index, line in enumerate(lines):
            if set(line.strip()) <= {
                '─',
                '┐',
                '└',
                '┘',
                '┌',
            } or line.startswith('┌'):
                continue
            if index and any(
                set(other.strip()) <= {'─', '┐', '└', '┘', '┌'}
                for other in lines[:index]
            ):
                return '\n'.join(lines[index:]).strip()
            break
        return '\n'.join(lines).strip()

    @staticmethod
    def _chat_session_id(raw: str) -> str:
        found = re.search(r'session_id:\s*(\S+)', raw)
        return found.group(1) if found else ''

    def _session_events(self) -> list[dict]:
        """This turn's transcript from the state DB's newest session."""
        rows = self._sessions_since(0)
        return [{'session_id': row[0]} for row in rows]

    def _sessions_since(self, started: float) -> list[tuple]:
        """(id, started_at) for the sessions this HOME recorded, newest
        first — hermes keeps them in ``.hermes/state.db``, not in
        session files (the ``session_*.json`` glob found nothing)."""
        import sqlite3  # noqa: PLC0415

        db = self._home / '.hermes' / 'state.db'
        if not db.is_file():
            return []
        try:
            with sqlite3.connect(f'file:{db}?mode=ro', uri=True) as conn:
                return conn.execute(
                    'SELECT id, started_at FROM sessions '
                    'WHERE started_at >= ? ORDER BY started_at DESC',
                    (started,),
                ).fetchall()
        except sqlite3.Error:
            return []

    def _find_session(self, previous: str, started: float = 0.0) -> str:
        """The newest session id hermes recorded under its HOME — the
        id ``--resume`` needs (verified round-trip: a resumed run
        recalls what the first was told)."""
        rows = self._sessions_since(started - 1)
        return rows[0][0] if rows else previous


# ── Claude Code on the run's own provider (the CI lane) ────────


class ProviderClaudeCodeLane(ClaudeCodeLane):
    """Claude Code on the provider a pytest worker carries.

    The CI port of the eval (``test_mcp_agent_*.py``) runs the same
    cases with the worker's ``E2E_PROVIDER_MAP`` provider — the same
    env ``test_mcp_real_client.py`` builds (the caller passes
    ``e2e_helpers.build_profile_env(provider, presets)``) — instead of
    this machine's model aliases. The CLI is the one the shared server
    runs its agents with (``own_server.agent_cli_path``)."""

    def __init__(self, profile_env: dict, cli: str):
        # name deliberately NOT CC-x: this is the CI lane, where the
        # model is whatever the run's provider map says.
        self.name = 'CC-CI'
        self.profile_env = profile_env
        self.cli = cli

    def prepare(
        self, run_dir: Path, sandbox: Path, mcp_url: str, token: str
    ) -> None:
        # ClaudeCodeLane.prepare parses the machine's aliases; skip it
        # and build the env the CI way instead.
        Lane.prepare(self, run_dir, sandbox, mcp_url, token)
        config_dir = sandbox / 'claude-config'
        config_dir.mkdir(parents=True, exist_ok=True)
        (sandbox / 'mcp.json').write_text(
            json.dumps({
                'mcpServers': {
                    'vibe-seller': {
                        'type': 'http',
                        'url': mcp_url,
                        'headers': {'Authorization': f'Bearer {token}'},
                    }
                }
            }),
            encoding='utf-8',
        )
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(('ANTHROPIC_', 'CLAUDE_'))
        }
        env.update(self.profile_env)
        env['CLAUDE_CONFIG_DIR'] = str(config_dir)
        env['DISABLE_AUTOUPDATER'] = '1'
        env['HOME'] = str(self.home)
        self.env = env


LANES = {
    'CC-G': lambda: ClaudeCodeLane('glm'),
    'CC-Q': lambda: ClaudeCodeLane('qwen'),
    'CX-M': lambda: CodexLane('minimax'),
    'CX-G': lambda: CodexLane('skypilot'),
    'HM-G': lambda: HermesLane('glm'),
    'HM-Q': lambda: HermesLane('qwen'),
}
