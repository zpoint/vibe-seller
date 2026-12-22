"""The wrapper's browser-start arm: typed failures + bounded retry.

C2's half of the generated wrapper script, split out of
``app/browser/wrapper.py`` (which sits at the repo's file-size
ceiling) and kept in its own module so the C1 lane's probe edits and
this failure-reporting contract cannot collide in one file.

The start API answers EVERY failure with a typed body
``{"detail": {"code", "message", "hint"}}``. The agent must never see
a bare "HTTP 500" — that is what made a task agent treat the failure
as a puzzle and SSH into a production machine (incident 97db66d2),
and what made another sleep-retry, swap browser sessions and run
diagnostics around a Ziniao account waiting for 2FA.

The agent runs the wrapper through its Bash tool, which gives ONE
command 120 s by default. The wrapper's own 120 s alarm covers only
the real browser-use call, not this start phase before it, so a start
phase that runs past 120 s ends as a bare tool timeout: no typed line,
the server never told — and the agent improvises. Hence:

- the whole start phase of one invocation has ONE budget
  (``START_PHASE_BUDGET_S``, well under 120 s). Each start POST's
  ``--max-time`` is what is left of it, and the POST names that in
  ``X-Vibe-Start-Budget`` so the route caps its own waits and answers
  in time;
- busy (503) and no answer (HTTP 000) are re-POSTed while the budget
  lasts; a TRANSIENT code (CLIENT_NOT_RUNNING / CDP_UNREACHABLE) gets
  ONE retry — the browser layer's in-layer recovery;
- a start still not up when the budget ends (busy, transient or no
  answer) is NOT the end of the task the first time: the wrapper says
  "run the same command once more", exits 1 and counts it. The
  SECOND such invocation in a row reports it through the same route
  (``X-Vibe-Start-Gave-Up: <last code>``), which ends the task typed;
  a successful start resets the count. The count lives beside the
  daemon's pid/sock, keyed by session — the same pattern as the
  120 s-timeout counter in ``wrapper.py``;
- any other failure is reported typed on first sight (the server has
  already ended the task): the typed line (code + hint + "report this
  to the user and stop"), exit 1;
- the start POST names the task it serves (``X-Vibe-Task``) so the
  server can end that task (the header only ever SELECTS this
  store's own live run — see ``app/browser/start_failure.py``).
"""

import math
import textwrap

from app.config import LOCALHOST

#: Seconds the whole start phase of ONE wrapper invocation may take:
#: every start POST, the waits between them, the readiness poll and the
#: failure report. The agent's Bash tool kills a command at 120 s by
#: default, and nothing typed reaches the agent or the server then, so
#: this stays well under it.
START_PHASE_BUDGET_S = 110

#: Seconds of the phase budget kept back from the start POSTs for what
#: follows them: the ownership probe (two 2 s curls) and the failure
#: report (``START_REPORT_MAX_TIME_S``).
START_TAIL_RESERVE_S = 10

#: The shortest start POST worth sending: with less budget left the
#: loop stops and the invocation ends as "not ready yet".
START_MIN_CALL_S = 5

#: ``--max-time`` of the report call (it starts nothing; the route only
#: records the failure and ends the task).
START_REPORT_MAX_TIME_S = 5

#: Seconds the wrapper waits before re-POSTing a busy / unanswered /
#: transient start (the client may just be coming up). A module
#: constant so tests can shrink it; the wrapper bakes the value in at
#: generation time.
START_RETRY_SLEEP_S = 5

#: The typed-failure reporter, defined as a bash function so the
#: transient-retry arm and the final failure arm share it. Reads the
#: HTTP code in ``$_start_http``, the response body in ``$_start_resp``
#: and the already-extracted taxonomy code in ``$_vs_code``.
START_FAILURE_FN = textwrap.dedent("""\
    # Report a failed browser start. Reads the HTTP code in
    # $_start_http, the response body in $_start_resp and the
    # already-extracted taxonomy code in $_vs_code.
    _vs_start_failed() {
      # The server types every failure; a body without a code means
      # it never answered (curl gave up, HTTP 000).
      _vs_code=${_vs_code:-BROWSER_START_FAILED}
      echo "ERROR: [$_vs_code] The store browser could not be started." >&2
      _vs_hint=$(printf '%s' "$_start_resp" \\
        | sed -n 's/.*"hint"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p' \\
        | head -1)
      if [ -n "$_vs_hint" ]; then
        echo "$_vs_hint" >&2
      fi
      printf '%s\\n' "$_start_resp" | head -3 >&2
      echo "This cannot be fixed from inside the task. Report this" \\
        "error to the user as-is (code $_vs_code) and stop; do NOT" \\
        "investigate the browser client, its files or its local" \\
        "API, and do not try to start the browser another way." >&2
      exit 1
    }
""")


def auto_start_block(
    *,
    slug: str,
    aux_autostart_arm: str,
    auth_header: str,
    port: int,
    store_id: str | None,
    runtime_dir: str,
) -> str:
    """The auto-start arm: ensure THIS server's CDP proxy is answering.

    Folds BOTH contracts into one block:
    - C1's OWNERSHIP probe: the listener on ``$CDP_HTTP`` must answer
      ``/vibe/instance`` with ``$VIBE_PROXY_ID`` (both defined by the
      wrapper body before this block). Liveness alone glued an agent
      onto whatever won the port — another server, or an agent-spawned
      CDP bridge. A listener without our id reads as "down": call the
      start API and follow the typed ``proxy_port`` it hands back (the
      server reallocates a foreign port).
    - C2's typed failure handling (``_vs_start_failed`` above) inside
      one phase budget (see the module docstring): a typed failure is
      reported as-is; busy / no answer / transient are retried while
      the budget lasts, and one invocation that ends that way asks for
      one more run before the next one ends the task.

    ``runtime_dir`` holds the per-session count of start phases in a
    row that ended without the browser (``BH_RUNTIME_DIR``).
    """
    start_url = (
        f'http://{LOCALHOST}:{port}/api/stores/'
        f'{store_id or "UNKNOWN"}/browser/start'
    )
    post_window = START_PHASE_BUDGET_S - START_TAIL_RESERVE_S
    # A retry is only worth its pause when a useful POST still fits
    # after it.
    retry_floor = START_MIN_CALL_S + math.ceil(float(START_RETRY_SLEEP_S))
    return textwrap.dedent(f"""\\
        # Auto-start: ensure THIS server's CDP proxy is answering.
        # _vs_proxy_ours is an OWNERSHIP probe, not a bare liveness
        # check (PR C1). Liveness alone glued this agent onto whatever
        # won the port — another vibe-seller server on the machine, or
        # an agent-spawned CDP bridge.
        _vs_proxy_ours() {{
          curl -s --max-time 2 "$CDP_HTTP/vibe/instance" 2>/dev/null | grep -qF "\"$VIBE_PROXY_ID\"" || return 1
          # Upstream liveness: the mux serves the ownership handshake
          # itself, so a 200 there says nothing about the browser
          # behind it — the mux answers /json/version 502 while its
          # browser is dead, and the start call must still fire
          # (found live: dead browser + live mux = hard failures).
          curl -sf -o /dev/null --max-time 2 "$CDP_HTTP/json/version" 2>/dev/null
        }}
        # Pause before a retry, or fail (return 1) when no useful POST
        # would fit in the budget after the pause.
        _vs_pause() {{
          [ $(({post_window} - (SECONDS - _vs_t0))) -ge {retry_floor} ] || return 1
          sleep {START_RETRY_SLEEP_S}
        }}
        case "$SESSION" in
          {aux_autostart_arm}{slug}|{slug}-*)
            # Start phases in a row that ended without the browser.
            _vs_sf_file="{runtime_dir}/start-fail-$SESSION.n"
            if ! _vs_proxy_ours; then
              # ONE budget for this whole start phase: the agent's Bash
              # tool ends a command at 120 s with nothing typed (see
              # app/browser/wrapper_start.py). Each POST may wait for
              # what is left of the POST window and tells the server so
              # (X-Vibe-Start-Budget), which caps its own waits.
              _vs_t0=$SECONDS
              _vs_transient=0
              _vs_last=''
              _vs_up=0
              while :; do
                _vs_left=$(({post_window} - (SECONDS - _vs_t0)))
                if [ "$_vs_left" -lt {START_MIN_CALL_S} ]; then
                  break
                fi
                _vs_rc=0
                _start_resp=$(curl -s -w '\\n%{{http_code}}' \\
                  -X POST \\{auth_header}
                  -H "Content-Type: application/json" \\
                  -H "X-Vibe-Task: ${{VIBE_TASK_ID:-}}" \\
                  -H "X-Vibe-Start-Budget: $_vs_left" \\
                  --max-time "$_vs_left" \\
                  "{start_url}" \\
                  2>/dev/null) || _vs_rc=$?
                _start_http=${{_start_resp##*$'\\n'}}
                case "$_start_http" in
                  2[0-9][0-9])
                    _vs_up=1
                    break
                    ;;
                  503)
                    # Busy, or Ziniao still starting (the server brings
                    # it up by itself): the start call is idempotent.
                    _vs_last=BROWSER_BUSY
                    echo "browser start busy: $(printf '%s' "$_start_resp" | head -1 | head -c 300)" >&2
                    _vs_pause || break
                    continue
                    ;;
                  [1-9][0-9][0-9]) ;;
                  *)
                    # No HTTP answer. Only a TIMEOUT (curl exit 28) is
                    # "not answered yet": a launch the server already
                    # began goes on without us, so ask again. Anything
                    # else (connection refused: no server is listening
                    # on its port) cannot recover by waiting — fail now.
                    if [ "$_vs_rc" != 28 ]; then
                      _vs_code=BROWSER_START_FAILED
                      _start_resp="browser start: the Vibe Seller server did not accept the connection (curl exit $_vs_rc)"
                      _vs_start_failed
                    fi
                    _vs_last=BROWSER_START_FAILED
                    echo "browser start: no answer from the server yet" >&2
                    _vs_pause || break
                    continue
                    ;;
                esac
                _vs_code=$(printf '%s' "$_start_resp" \\
                  | sed -n 's/.*"code"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p' \\
                  | head -1)
                case "$_vs_code" in
                  CLIENT_NOT_RUNNING|CDP_UNREACHABLE)
                    # TRANSIENT (client just coming up, CDP not
                    # answering yet): ONE retry in this invocation.
                    _vs_last=$_vs_code
                    if [ "$_vs_transient" -lt 1 ]; then
                      _vs_transient=1
                      echo "browser start transient error [$_vs_code]; retrying once" >&2
                      _vs_pause || break
                      continue
                    fi
                    break
                    ;;
                esac
                # Any other failure: the server has already ended the
                # task. Report it typed.
                rm -f "$_vs_sf_file" 2>/dev/null || true
                _vs_start_failed
              done
              if [ "$_vs_up" = 0 ] && _vs_proxy_ours; then
                # A launch that outlived our calls finished meanwhile.
                _vs_up=2
              fi
              if [ "$_vs_up" = 0 ]; then
                _vs_n=$(cat "$_vs_sf_file" 2>/dev/null || echo 0)
                case "$_vs_n" in ''|*[!0-9]*) _vs_n=0 ;; esac
                _vs_n=$((_vs_n + 1))
                if [ "$_vs_n" -lt 2 ]; then
                  mkdir -p "{runtime_dir}" 2>/dev/null || true
                  printf '%s' "$_vs_n" > "$_vs_sf_file" 2>/dev/null || true
                  echo "BROWSER NOT READY YET [$_vs_last]: the store browser is" \\
                    "still starting, or another launch is using it. Run the" \\
                    "same command once more. If that also fails, the task" \\
                    "ends and the user is told why." >&2
                  exit 1
                fi
                # The second start phase in a row without the browser:
                # report it through the start route (it starts nothing),
                # which ends the task typed.
                rm -f "$_vs_sf_file" 2>/dev/null || true
                _start_resp=$(curl -s -w '\\n%{{http_code}}' \\
                  -X POST \\{auth_header}
                  -H "Content-Type: application/json" \\
                  -H "X-Vibe-Task: ${{VIBE_TASK_ID:-}}" \\
                  -H "X-Vibe-Start-Gave-Up: $_vs_last" \\
                  --max-time {START_REPORT_MAX_TIME_S} \\
                  "{start_url}" \\
                  2>/dev/null) || true
                _start_http=${{_start_resp##*$'\\n'}}
                _vs_code=$_vs_last
                _vs_start_failed
              fi
              # The server may have REALLOCATED the proxy port (the
              # baked one was foreign): follow the typed proxy_port the
              # start API hands back — same pattern as the aux arm
              # following its ws endpoint.
              _vs_port=$(printf '%s' "$_start_resp" | sed -n 's/.*"proxy_port"[[:space:]]*:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p' | head -1)
              case "$_vs_port" in
                ''|*[!0-9]*) ;;
                *) PROXY_PORT="$_vs_port"
                   CDP_HTTP="http://{LOCALHOST}:$PROXY_PORT" ;;
              esac
              # Poll for the proxy to answer as OURS, inside the budget.
              while [ $((SECONDS - _vs_t0)) -lt {post_window} ]; do
                if _vs_proxy_ours; then
                  break
                fi
                sleep 1
              done
            fi
            # Final readiness check: our instance must answer.
            if ! _vs_proxy_ours; then
              echo "ERROR: CDP proxy at $CDP_HTTP not ready after auto-start (it does not serve this server's instance id)" >&2
              exit 1
            fi
            rm -f "$_vs_sf_file" 2>/dev/null || true
            ;;
        esac
    """)
