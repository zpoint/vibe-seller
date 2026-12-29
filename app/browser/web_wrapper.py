"""Store-less orchestrator "web" browser-use wrapper generation (0.13).

Generates ``$VIBE_HOME/bin/_web/browser-use`` — the wrapper for no-store
(orchestrator) tasks. Split out of ``wrapper.py`` (per-store wrapper) so
each stays a focused, readable module; keep the shared env-injection +
wedge-recovery logic in sync between the two.

Like the per-store wrapper, this targets browser-use 0.13: connection
identity is injected via ``BU_NAME``/``BU_CDP_WS`` env vars (not flags),
and the agent drives the browser by piping Python via a heredoc/`-c`.
"""

import logging
import stat
import textwrap

from app.browser.bu_binary import resolve_harness
from app.browser.worker_slots import (
    indent_block,
    max_worker_slots,
    worker_flag_arm,
    worker_init_block,
    worker_resolve_block,
    worker_session_regex_fragment,
)
from app.browser.wrapper import atomic_write_script
from app.browser.wrapper_files import ensure_agent_helpers
from app.config import (
    BACKEND_PORT,
    BH_AGENT_WORKSPACE,
    BH_RUNTIME_DIR,
    BH_TMP_DIR,
    BROWSER_USE_BIN_DIR,
    LOCALHOST,
    WEB_BROWSER_SLUG,
)
from app.platform import safe_chmod

logger = logging.getLogger(__name__)

# Directory for browser-use wrapper scripts (shared with wrapper.py).
_BIN_DIR = BROWSER_USE_BIN_DIR


def write_web_browser_use_wrapper(
    proxy_port: int,
    api_port: int | None = None,
    api_token: str | None = None,
    headless: bool = True,
    instance_id: str | None = None,
) -> None:
    """Generate the orchestrator "web" browser-use wrapper (0.13).

    Creates ``~/.vibe-seller/bin/_web/browser-use`` for no-store
    (orchestrator) tasks. Unlike the per-store wrapper this browser is
    NOT tied to any store: it's a single generic Chrome session for
    neutral public web work (search, tracking/logistics pages,
    research). It is Chrome-only — no Ziniao routing and no
    ``{slug}-aux`` split — so this is a deliberately simpler sibling of
    :func:`write_browser_use_wrapper`, but shares its liveness
    contract (PR C1): the auto-start probe requires the proxy to
    answer ``/vibe/instance`` with THIS server instance's
    ``instance_id``, and the port it ends on follows the typed
    ``proxy_port`` the start API returns.

    Session naming: ``web`` (interactive) or ``web-{VIBE_TASK_ID[:8]}``
    (per task, so concurrent orchestrator tasks get isolated daemons,
    multiplexed through CDPMuxProxy by ``VIBE_TASK_ID``). Auto-start
    hits ``POST /api/browser/web/start`` (no store id).

    ``headless`` is accepted for signature compatibility but unused: 0.13
    attaches to the Chrome our backend launched (via the CDP proxy), so
    window visibility is the backend's concern, not a browser-use flag.
    """
    wrapper_dir = _BIN_DIR / WEB_BROWSER_SLUG
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    wrapper_path = wrapper_dir / 'browser-use'

    # An absolute REAL_BU is a correctness requirement, not a nicety —
    # see app/browser/bu_binary.py. Raises rather than emitting a
    # wrapper that would exec itself.
    real_bu = resolve_harness()

    port = api_port or BACKEND_PORT

    auth_header = ''
    if api_token:
        auth_header = (
            f'\n                  -H "Authorization: Bearer {api_token}" \\'
        )

    # Parallel worker slots — identical contract to the per-store
    # wrapper (see app/browser/worker_slots.py). An orchestrator task
    # that fans work out to concurrent subagents needs the same
    # separate-daemon/separate-mux-client guarantee on the web browser.
    slots = max_worker_slots()
    worker_init = indent_block(worker_init_block(slots), 8)
    worker_arm = indent_block(worker_flag_arm(slots), 12)
    worker_resolve = indent_block(worker_resolve_block(slots), 8)
    worker_re = worker_session_regex_fragment(slots)
    worker_tail = f'({worker_re})?' if worker_re else ''
    session_re = f'^web(-[0-9a-fA-F]{{8}})?{worker_tail}$'
    session_help = 'web, web-{8-hex-chars}' + (
        f', + optional -w1..-w{slots} worker tail' if slots else ''
    )

    script = textwrap.dedent(f"""\
        #!/usr/bin/env bash
        # Auto-generated browser-use wrapper for the orchestrator web
        # browser (store-less). Do not edit — regenerated on task start.
        set -euo pipefail

        # Strip system proxy env so the daemon's CDP WebSocket goes
        # straight to localhost instead of via ClashX/etc.
        unset http_proxy HTTP_PROXY https_proxy HTTPS_PROXY all_proxy ALL_PROXY

        REAL_BU="{real_bu}"

        # This server's proxy port + instance id (PR C1 — see the
        # per-store wrapper for the full contract): only a mux that
        # answers /vibe/instance with VIBE_PROXY_ID is "alive", and
        # PROXY_PORT may be refreshed by the start API's typed
        # proxy_port when the baked port was reallocated.
        PROXY_PORT={proxy_port}
        VIBE_PROXY_ID="{instance_id or ''}"
        CDP_HTTP="http://{LOCALHOST}:$PROXY_PORT"

        # Reject agent attempts to hijack the managed connection.
        for _v in BU_NAME BU_CDP_URL BU_CDP_WS BU_AUTOSPAWN; do
          if [ -n "${{!_v:-}}" ]; then
            echo "ERROR: $_v is managed by the wrapper — do not set it." >&2
            exit 1
          fi
        done
        unset BROWSER_USE_API_KEY BU_AUTOSPAWN 2>/dev/null || true

        # Isolate browser_harness daemon state under vibe-seller (SHARED so
        # each daemon file carries its BU_NAME for the reaper).
        export BH_RUNTIME_DIR="{BH_RUNTIME_DIR}"
        export BH_RUNTIME_DIR_SHARED=1
        export BH_TMP_DIR="{BH_TMP_DIR}"
        export BH_TMP_DIR_SHARED=1
        # Vibe Seller's helpers — same as the per-store wrapper.
        export BH_AGENT_WORKSPACE="{BH_AGENT_WORKSPACE}"
        # No horse-emoji title prefix on driven tabs (pages can observe
        # it) — same as the per-store wrapper.
        export BH_TAB_MARKER=0
        # No telemetry upload of scripts or output — same as the
        # per-store wrapper.
        export BH_TELEMETRY=0
        export ANONYMIZED_TELEMETRY=false
        # The CLI names itself in its hints (`--reload`, doctor): the
        # agent only ever has the wrapper, called browser-use. The
        # update check would otherwise tell the agent to upgrade an
        # install that Vibe Seller manages.
        export BH_CLI_NAME=browser-use
        export BH_UPDATE_CHECK=0

        # Per-task session: each task gets its own daemon so concurrent
        # orchestrator tasks never collide on one session config.
        if [ -n "${{VIBE_TASK_ID:-}}" ]; then
          SESSION="web-${{VIBE_TASK_ID:0:8}}"
        else
          SESSION="web"
        fi

        # Parallel worker slots (--worker N). Declared before the arg
        # loop so `set -u` holds even when the flag is absent.
        {worker_init}
        # The CLI has no subcommands: the agent pipes Python on stdin
        # (heredoc). Intercept the isolation-relevant flags and the
        # commands that manage the install.
        PASSTHROUGH=()
        while [ $# -gt 0 ]; do
          case "$1" in
            {worker_arm}
            --session|--session=*)
              case "$1" in
                --session) shift; _REQ_SESSION="${{1:-}}"; shift ;;
                *)         _REQ_SESSION="${{1#--session=}}"; shift ;;
              esac
              _SESSION_GIVEN=1
              if [ -n "${{VIBE_TASK_ID:-}}" ]; then
                echo "ERROR: --session is auto-assigned per task ($SESSION). Use --worker N for a parallel slot." >&2
                exit 1
              fi
              SESSION="$_REQ_SESSION"
              ;;
            --cdp-url|--cdp-url=*|--cdp-ws|--cdp-ws=*)
              echo "ERROR: the CDP endpoint is managed by the wrapper" >&2
              exit 1
              ;;
            --update|--update=*)
              echo "ERROR: --update is not allowed" >&2
              exit 1
              ;;
            --mcp|--mcp=*)
              echo "ERROR: --mcp is not allowed" >&2
              exit 1
              ;;
            --connect|--connect=*)
              echo "ERROR: --connect is not allowed" >&2
              exit 1
              ;;
            --profile|--profile=*)
              echo "ERROR: --profile is not allowed" >&2
              exit 1
              ;;
            *)
              PASSTHROUGH+=("$1")
              shift
              ;;
          esac
        done

        # The install is managed by Vibe Seller: the agent never signs
        # in, sends feedback, installs skills or updates the CLI.
        case "${{PASSTHROUGH[0]:-}}" in
          auth|feedback|skill|telemetry|recordings|video|mac-approve)
            echo "ERROR: '${{PASSTHROUGH[0]}}' is not available through this wrapper" >&2
            exit 1
            ;;
        esac

        # Command forms older versions had. The real CLI answers them with
        # a bare usage text; say what to do instead.
        case "${{PASSTHROUGH[0]:-}}" in
          open|state|screenshot|eval|cookies|python|run|connect|close|sessions|profile|cloud|daemon|record|mcp|click|input|type|keys|scroll|get|tab|-c|--code|--json|--headed)
            echo "ERROR: '${{PASSTHROUGH[0]}}' is not a browser-use command any more." >&2
            echo "browser-use runs Python that you pipe in on stdin:" >&2
            echo "  browser-use <<'PY'" >&2
            echo "  new_tab(\"https://example.com\")" >&2
            echo "  print(page_info())" >&2
            echo "  PY" >&2
            echo "Each old command and its replacement: the browser-harness skill, \"Forms from older versions\"." >&2
            exit 2
            ;;
        esac

        {worker_resolve}
        # Validate session format: web / web-{{8hex}}, optionally with a
        # `-w<N>` parallel-worker tail.
        if [[ ! "$SESSION" =~ {session_re} ]]; then
            echo "ERROR: session '$SESSION' not allowed. Allowed: {session_help}" >&2
            exit 1
        fi

        # capture_screenshot() writes a fixed shot.png into BH_TMP_DIR, so
        # one dir for every session handed a task another store's picture.
        export BH_TMP_DIR="{BH_TMP_DIR}/$SESSION"
        # Tabs belong to an owner, by default the agent's session id,
        # which changes whenever Claude Code resumes and is shared by
        # its sub-agents. The session this wrapper resolved is stable
        # per task and per --worker slot, so a resumed task keeps its
        # tabs and parallel slots never share them.
        export BH_OWNER="$SESSION"

        # Auto-start: ensure THIS server's web CDP proxy is answering.
        # _vs_proxy_ours is an OWNERSHIP probe (PR C1), not a bare
        # liveness check: the listener must answer /vibe/instance with
        # this server's baked instance id, so another server's proxy
        # (or an agent-spawned CDP bridge) never reads as alive.
        _vs_proxy_ours() {{
          curl -s --max-time 2 "$CDP_HTTP/vibe/instance" 2>/dev/null | grep -qF "\\"$VIBE_PROXY_ID\\"" || return 1
          # Upstream liveness: the mux serves the ownership
          # handshake itself, so a 200 there says nothing about
          # the browser behind it — the mux answers
          # /json/version 502 while its browser is dead, and
          # the start call must still fire (found live: dead
          # browser + live mux = hard failures).
          curl -sf -o /dev/null --max-time 2 "$CDP_HTTP/json/version" 2>/dev/null
        }}
        if ! _vs_proxy_ours; then
          _start_resp=$(curl -s -w '\\n%{{http_code}}' \\
            -X POST \\{auth_header}
            -H "Content-Type: application/json" \\
            --max-time 90 \\
            "http://{LOCALHOST}:{port}/api/browser/web/start" \\
            2>/dev/null) || true
          _start_http=${{_start_resp##*$'\\n'}}
          if ! [ "$_start_http" -ge 200 ] 2>/dev/null \\
             || ! [ "$_start_http" -lt 300 ] 2>/dev/null; then
            echo "ERROR: web browser start API failed (HTTP ${{_start_http:-unavailable}})" >&2
            echo "$_start_resp" | head -5 >&2
            exit 1
          fi
          # Follow a REALLOCATED port, when the baked one was foreign.
          _vs_port=$(printf '%s' "$_start_resp" | sed -n 's/.*"proxy_port"[[:space:]]*:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p' | head -1)
          case "$_vs_port" in
            ''|*[!0-9]*) ;;
            *) PROXY_PORT="$_vs_port"
               CDP_HTTP="http://{LOCALHOST}:$PROXY_PORT" ;;
          esac
          _n=0
          while [ "$_n" -lt 60 ]; do
            if _vs_proxy_ours; then
              break
            fi
            sleep 1
            _n=$((_n + 1))
          done
        fi
        if ! _vs_proxy_ours; then
          echo "ERROR: CDP proxy at $CDP_HTTP not ready after auto-start (it does not serve this server's instance id)" >&2
          exit 1
        fi

        # Inject the CDP endpoint + daemon identity as env vars. Each task
        # connects via CDPMuxProxy under its own client id (VIBE_TASK_ID)
        # for tab isolation; $WORKER_SUFFIX (`-w<N>` or empty) extends
        # that to each parallel worker slot, and lands on BOTH the daemon
        # name and the client id so the two can never disagree.
        export BU_NAME="$SESSION"
        if [ -n "${{VIBE_TASK_ID:-}}" ]; then
          CLIENT_ID="${{VIBE_TASK_ID}}${{WORKER_SUFFIX}}"
        else
          CLIENT_ID="manual-$SESSION"
        fi
        export BU_CDP_WS="ws://{LOCALHOST}:$PROXY_PORT/client-${{CLIENT_ID}}"

        # Wedge recovery: bound each call with a hard timeout (perl alarm;
        # macOS has no GNU timeout). On a wedge, reload this session's
        # daemon and surface the error — no blind retry (a 0.13 heredoc
        # may mutate the page, so re-running is unsafe; the agent
        # re-issues against the fresh daemon).
        # exec explicit-program form (see wrapper.py): a bare
        # `exec @ARGV` with a single element routes perl through
        # `/bin/sh -c`, which strips backslashes from the Windows
        # $REAL_BU path. The BLOCK form always uses execvp, no shell.
        set +e
        perl -e 'alarm shift; exec {{$ARGV[0]}} @ARGV' 120 "$REAL_BU" ${{PASSTHROUGH[@]+"${{PASSTHROUGH[@]}}"}}
        _vs_rc=$?
        set -e
        if [ "$_vs_rc" -eq 142 ]; then
          echo "[web-wrapper] browser-use timed out (120s) — reloading daemon '$SESSION'" >&2
          BU_NAME="$SESSION" "$REAL_BU" --reload >/dev/null 2>&1 || true
        fi
        exit "$_vs_rc"
    """)

    # Atomic write — same contract as the per-store wrapper (see
    # atomic_write_script): the server may rewrite this file while an
    # older invocation is mid-auto-start.
    ensure_agent_helpers()
    atomic_write_script(wrapper_path, script)
    safe_chmod(wrapper_path, stat.S_IRWXU)  # 700 — owner-only (contains token)
    logger.info(
        'Wrote web browser-use wrapper: %s (proxy=%s)',
        wrapper_path,
        proxy_port,
    )
