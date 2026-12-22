"""The wrapper's browser-start arm: typed failures + transient retry.

C2's half of the generated wrapper script, split out of
``app/browser/wrapper.py`` (which sits at the repo's file-size
ceiling) and kept in its own module so the C1 lane's probe edits and
this failure-reporting contract cannot collide in one file.

The start API answers EVERY failure with a typed body
``{"detail": {"code", "message", "hint"}}``. The agent must never see
a bare "HTTP 500" — that is what made a task agent treat the failure
as a puzzle and SSH into a production machine (incident 97db66d2),
and what made another sleep-retry, swap browser sessions and run
diagnostics around a Ziniao account waiting for 2FA:

- busy (503) is re-POSTed a bounded number of times, and a TRANSIENT
  code (CLIENT_NOT_RUNNING / CDP_UNREACHABLE) gets exactly ONE retry
  — the browser layer's in-layer recovery;
- the wrapper marks its LAST attempt (``X-Vibe-Start-Final: 1``): a
  failure there, like any non-transient failure, ends the task
  server-side before this call returns;
- every failure prints the typed line (code + hint + "report this to
  the user and stop") and exits 1;
- a start call that got NO answer (HTTP 000) is reported through the
  same route (``X-Vibe-Start-No-Answer: 1``) so the server ends the
  task typed — seen only failing for the rest of its run, never
  recovering;
- the start POST names the task it serves (``X-Vibe-Task``) so the
  server can end that task (the header only ever SELECTS this
  store's own live run — see ``app/browser/start_failure.py``).
"""

import textwrap

from app.config import LOCALHOST

#: Seconds the wrapper waits before its ONE retry of a transient
#: browser-start failure (the client may just be coming up). A module
#: constant so tests can shrink it; the wrapper bakes the value in at
#: generation time.
START_TRANSIENT_RETRY_SLEEP_S = 5

#: Seconds one start call may wait for the server's answer (curl
#: ``--max-time``). The route answers within its wait budget
#: (``VIBE_BROWSER_LOCK_WAIT_S``, 60 s: Ziniao coming up + the launch
#: lock) plus one bounded launch (``VIBE_BROWSER_START_TIMEOUT_S``,
#: 180 s), so 240 s is its worst case; 10 s on top keeps curl from
#: giving up on an answer already on its way (that reads as HTTP 000,
#: "no answer"). Ziniao's WebDriver guide also asks for at least 120 s
#: on every request to its client, which the old 90 s did not give.
START_CALL_MAX_TIME_S = 250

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
    - C2's typed failure handling (``_vs_start_failed`` above): a
      taxonomy-coded start failure is reported as-is and ends the
      call; TRANSIENT codes get exactly one retry.
    """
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
        case "$SESSION" in
          {aux_autostart_arm}{slug}|{slug}-*)
            if ! _vs_proxy_ours; then
              # Attempt to start browser via API. 503 = busy, or Ziniao
              # still starting (the server relaunches it by itself): the
              # start call is idempotent, so ask again, a bounded number
              # of times.
              _try=0
              _vs_transient=0
              while :; do
                # The LAST attempt: the third, or the one after the
                # single transient retry. A failure on it ends the task
                # server-side (busy and transient included).
                _vs_final=0
                if [ "$_try" -ge 2 ] || [ "$_vs_transient" -ge 1 ]; then
                  _vs_final=1
                fi
                _start_resp=$(curl -s -w '\\n%{{http_code}}' \\
                  -X POST \\{auth_header}
                  -H "Content-Type: application/json" \\
                  -H "X-Vibe-Task: ${{VIBE_TASK_ID:-}}" \\
                  -H "X-Vibe-Start-Final: $_vs_final" \\
                  --max-time {START_CALL_MAX_TIME_S} \\
                  "http://{LOCALHOST}:{port}/api/stores/{store_id or 'UNKNOWN'}/browser/start" \\
                  2>/dev/null) || true
                _start_http=${{_start_resp##*$'\\n'}}
                _try=$((_try + 1))
                if [ "$_start_http" = "503" ] && [ "$_vs_final" = 0 ]; then
                  echo "browser start busy (try $_try/3): $(printf '%s' "$_start_resp" | head -1 | head -c 300)" >&2
                  sleep 5
                  continue
                fi
                if [ "$_start_http" -ge 200 ] 2>/dev/null \\
                   && [ "$_start_http" -lt 300 ] 2>/dev/null; then
                  break
                fi
                # Failed. A TRANSIENT taxonomy code (client just coming
                # up, CDP not answering yet) is worth exactly ONE
                # retry; anything else — and a second transient
                # failure — is reported typed and ends the call.
                _vs_code=$(printf '%s' "$_start_resp" \\
                  | sed -n 's/.*"code"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p' \\
                  | head -1)
                case "$_vs_code" in
                  CLIENT_NOT_RUNNING|CDP_UNREACHABLE)
                    if [ "$_vs_final" = 0 ]; then
                      _vs_transient=$((_vs_transient + 1))
                      echo "browser start transient error [$_vs_code]; retrying once" >&2
                      sleep {START_TRANSIENT_RETRY_SLEEP_S}
                      continue
                    fi
                    ;;
                esac
                # No answer at all (HTTP 000: refused, or nothing back
                # within the curl budget): report it through the same
                # start route, which ends the task typed — it never
                # recovered on its own in the runs where it was seen.
                case "${{_start_http:-000}}" in
                  000|'')
                    _start_resp=$(curl -s -w '\\n%{{http_code}}' \\
                      -X POST \\{auth_header}
                      -H "Content-Type: application/json" \\
                      -H "X-Vibe-Task: ${{VIBE_TASK_ID:-}}" \\
                      -H "X-Vibe-Start-No-Answer: 1" \\
                      --max-time 30 \\
                      "http://{LOCALHOST}:{port}/api/stores/{store_id or 'UNKNOWN'}/browser/start" \\
                      2>/dev/null) || true
                    _vs_code=BROWSER_START_FAILED
                    ;;
                esac
                _vs_start_failed
              done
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
              # Poll for the proxy to answer as OURS.
              _n=0
              while [ "$_n" -lt 60 ]; do
                if _vs_proxy_ours; then
                  break
                fi
                sleep 1
                _n=$((_n + 1))
              done
            fi
            # Final readiness check: our instance must answer.
            if ! _vs_proxy_ours; then
              echo "ERROR: CDP proxy at $CDP_HTTP not ready after auto-start (it does not serve this server's instance id)" >&2
              exit 1
            fi
            ;;
        esac
    """)
