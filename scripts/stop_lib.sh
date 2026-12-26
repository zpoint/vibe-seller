# Helpers for stop.sh. Sourced by it and called directly by
# tests/unit/test_stop_sh.py; never executed on its own.
#
# The default stop is broad, so nothing of the server's leaks: every
# process with a socket on the port, plus the server's process tree and
# the browsers running its profiles. Only a process that is NOT the
# server's own may be spared, and only two kinds: a proxy/VPN program
# and the user's everyday browser (``spared_process``).
#
# --scoped is narrow: only THIS project's uvicorn server and that
# server's own descendants may be signalled; every unrelated process on
# the machine is out of bounds.

# Repo root (the directory that holds .pids_<port>, one up from here).
STOP_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# True when PID is running this project's server command line.
# Substring match on `uvicorn app.main:app`: a reused PID (or some
# other listener on the port) never qualifies.
is_project_uvicorn() {
    local pid="$1" cmd
    cmd=$(ps -ww -o command= -p "$pid" 2>/dev/null)
    [ -n "$cmd" ] || return 1
    case "$cmd" in
        *"uvicorn app.main:app"*) return 0 ;;
    esac
    return 1
}

# Print the PIDs LISTENing on the TCP port.
port_listener_pids() {
    lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null
}

# Print the PIDs recorded in .pids_<port> that still run the server: a
# stale file can name a reused PID, i.e. a stranger.
recorded_server_pids() {
    local pid file="$STOP_LIB_DIR/.pids_$1"
    [ -f "$file" ] || return 0
    for pid in $(cat "$file"); do
        is_project_uvicorn "$pid" && echo "$pid"
    done
    return 0
}

# Print the PIDs stop.sh --scoped may signal for the given port: the
# project's uvicorn LISTENing on it and/or recorded for it.
scoped_server_pids_for_port() {
    local port="$1" pid seen=" " out=""
    for pid in $(port_listener_pids "$port") $(recorded_server_pids "$port")
    do
        case "$seen" in *" $pid "*) continue ;; esac
        if is_project_uvicorn "$pid"; then
            out="$out $pid"
            seen="$seen$pid "
        fi
    done
    out=$(echo "$out" | xargs)
    [ -n "$out" ] && echo "$out"
    return 0
}

# Print every descendant PID of $1 (recursive `pgrep -P`).
descendant_pids() {
    local pid="$1" child
    for child in $(pgrep -P "$pid" 2>/dev/null); do
        echo "$child"
        descendant_pids "$child"
    done
    return 0
}

# Write "PID<TAB>COMMAND" for $1 and its descendants to file $2.
# The command line is what the reaper re-checks later, so a PID reused
# by another process after the snapshot is never signalled.
snapshot_process_tree() {
    local pid="$1" out="$2" p
    : > "$out"
    for p in $pid $(descendant_pids "$pid"); do
        printf '%s\t%s\n' "$p" "$(ps -ww -o command= -p "$p" 2>/dev/null)" >> "$out"
    done
}

# SIGTERM, then SIGKILL, only the snapshot survivors whose command
# line still matches what we recorded. Reparented orphans (they may
# now belong to launchd/init) are caught by PID from the snapshot;
# anything else on the machine is untouched.
reap_tree_snapshot() {
    local snap="$1" pid cmd live victims=""
    while IFS="$(printf '\t')" read -r pid cmd; do
        [ -n "$pid" ] || continue
        live=$(ps -ww -o command= -p "$pid" 2>/dev/null)
        [ -n "$live" ] || continue
        [ "$live" = "$cmd" ] || continue
        victims="$victims $pid"
    done < "$snap"
    victims=$(echo "$victims" | xargs)
    [ -z "$victims" ] && return 0
    kill -TERM $victims 2>/dev/null
    sleep 1
    victims=""
    while IFS="$(printf '\t')" read -r pid cmd; do
        [ -n "$pid" ] || continue
        live=$(ps -ww -o command= -p "$pid" 2>/dev/null)
        [ -n "$live" ] || continue
        [ "$live" = "$cmd" ] || continue
        victims="$victims $pid"
    done < "$snap"
    victims=$(echo "$victims" | xargs)
    [ -z "$victims" ] && return 0
    kill -KILL $victims 2>/dev/null
    return 0
}

# The environment of PID $1, one NAME=value per line. macOS has no
# /proc: `ps eww` appends the environment to the command line there.
# (It shows none for Apple's own binaries, such as /bin/sleep.)
env_lines() {
    if [ -d /proc ]; then
        tr '\0' '\n' 2>/dev/null < "/proc/$1/environ"
    else
        ps eww -o command= -p "$1" 2>/dev/null | tr ' ' '\n'
    fi
}

# The VIBE_HOME a server pid runs with (read BEFORE it is stopped —
# the environment dies with the process). Empty when it cannot be
# read, which disables home reaping for that pid.
server_vibe_home() {
    env_lines "$1" | sed -n 's/^VIBE_HOME=//p' | head -1
}

# PIDs whose environment is worth reading for home $1. /proc is cheap
# to read per process; on macOS one `ps` call narrows the table first.
candidate_pids() {
    if [ -d /proc ]; then
        ls /proc | grep -E '^[0-9]+$'
    else
        ps eww -axo pid=,command= | grep -F "VIBE_HOME=$1" | awk '{print $1}'
    fi
}

# Print the live leftovers of THIS home: processes whose environment
# both carries this exact VIBE_HOME and marks them as a task agent's
# (``VIBE_TASK_ID`` — every agent-started process inherits it, however
# detached) or a browser-use daemon (``BH_RUNTIME_DIR`` under this
# home). Nothing else: never another instance's (each has its own
# VIBE_HOME), never production's, and never a shell that merely
# exported the same VIBE_HOME without a task marker. The server pid
# itself is excluded (the caller is stopping it).
home_leftover_pids() {
    local home="$1" self_pid="$2" pid env
    for pid in $(candidate_pids "$home"); do
        [ "$pid" = "$self_pid" ] && continue
        env="$(env_lines "$pid")"
        printf '%s\n' "$env" | grep -qx "VIBE_HOME=$home" || continue
        if printf '%s\n' "$env" | grep -q '^VIBE_TASK_ID=' \
            || printf '%s\n' "$env" | grep -q "^BH_RUNTIME_DIR=$home/r"; then
            echo "$pid"
        fi
    done
    return 0
}

# Reap the leftovers of THIS home: SIGTERM, then SIGKILL the ones
# still there. Native Windows servers do not run stop.sh; their task
# leftovers are covered by the per-task job objects in
# app/task_reaper.py.
reap_home_leftovers() {
    local home="$1" self_pid="$2" pid count=0
    [ -n "$home" ] || return 0
    for pid in $(home_leftover_pids "$home" "$self_pid"); do
        kill -TERM "$pid" 2>/dev/null && count=$((count + 1))
    done
    # Escalate after a short grace, and drop this home's daemon pid
    # files even if their daemons already died.
    sleep 1
    for pid in $(home_leftover_pids "$home" "$self_pid"); do
        kill -KILL "$pid" 2>/dev/null
    done
    rm -f "$home"/r/bu-*.pid "$home"/r/bu-*.sock 2>/dev/null
    [ "$count" -gt 0 ] && echo "  reaped $count leftover(s) of VIBE_HOME=$home"
    return 0
}

# The executable PID is really running: not argv[0], which any process
# can set.
exe_path() {
    local exe
    if [ -d /proc ]; then
        exe=$(readlink "/proc/$1/exe" 2>/dev/null)
        echo "${exe% (deleted)}"
    else
        lsof -a -p "$1" -d txt -Fn 2>/dev/null | sed -n 's/^n//p' | head -1
    fi
}

# True when PID is a proxy/VPN program or a web browser, by executable.
# A browser with the web UI open, or a proxy relaying to the server,
# holds a socket on the port and must survive the stop. Add executable
# names (globs, comma-separated) with VIBE_STOP_KEEP. Never ask this
# about the server's own processes: their names prove nothing.
spared_process() {
    local exe base pattern patterns
    exe=$(exe_path "$1" | tr '[:upper:]' '[:lower:]')
    [ -n "$exe" ] || return 1
    base="${exe##*/}"
    case "$base" in
        clash* | *mihomo* | v2ray* | xray | sing-box* | surge* \
            | shadowsocks* | ss-local | ss-redir | sslocal | trojan* \
            | hysteria* | hiddify* | nekoray* | nekobox* | stash \
            | shadowrocket | privoxy | proxyman | charles | tailscale* \
            | openvpn | wireguard-go | ssh | sshd*) return 0 ;;
        chrome | chromium | chromium-browser | firefox | firefox-bin \
            | firefox-esr | msedge | brave | brave-browser | opera \
            | vivaldi-bin | safari | webkitnetworkprocess \
            | com.apple.webkit.networking) return 0 ;;
    esac
    # macOS app bundles, whose helper processes are named otherwise.
    case "$exe" in
        */"google chrome"*.app/* | */"microsoft edge"*.app/* \
            | */"brave browser"*.app/* | */firefox*.app/* \
            | */safari.app/* | */arc.app/* | */opera*.app/* \
            | */vivaldi.app/* | */chromium.app/*) return 0 ;;
    esac
    IFS=',' read -r -a patterns <<< "${VIBE_STOP_KEEP:-}"
    for pattern in "${patterns[@]}"; do
        pattern=$(echo "$pattern" | tr '[:upper:]' '[:lower:]')
        # shellcheck disable=SC2254  # a glob on purpose
        case "$base" in $pattern) return 0 ;; esac
    done
    return 1
}

# Print the browsers (and their children) running a profile under home
# $1: ours even after they detached from the server's process tree.
profile_browser_pids() {
    local pid
    for pid in $(ps -ww -A -o pid=,command= \
        | grep -F -- "--user-data-dir=$1/" | awk '{print $1}'); do
        echo "$pid"
        descendant_pids "$pid"
    done
    return 0
}

# Print "PID<TAB>COMMAND" for everything the default stop signals on
# port $1, the server first. Collected before anything is killed: once
# the server dies, its children are reparented and no longer findable.
default_stop_plan() {
    local port="$1" pid home roots own="" self
    roots=$({
        for pid in $(port_listener_pids "$port"); do
            is_project_uvicorn "$pid" && echo "$pid"
        done
        recorded_server_pids "$port"
    } | awk '!seen[$0]++')
    for pid in $roots; do
        home="$(server_vibe_home "$pid")"
        own="$own $(descendant_pids "$pid")"
        own="$own $(profile_browser_pids "${home:-$HOME/.vibe-seller}")"
    done
    own=" $(echo $roots $own) "
    # Never this script, its subshells, or the restart.sh waiting on it.
    self=" $$ $(echo $(descendant_pids $$)) "
    case "$(ps -ww -o command= -p "$PPID" 2>/dev/null)" in
        *restart.sh*) self="$self$PPID " ;;
    esac
    for pid in $({
        printf '%s\n' $own
        lsof -nP -iTCP:"$port" -t 2>/dev/null
    } | awk '!seen[$0]++'); do
        case "$self" in *" $pid "*) continue ;; esac
        case "$own" in
            *" $pid "*) ;;
            *)
                if spared_process "$pid"; then
                    echo "  leaving PID $pid running (proxy or your own" \
                        "browser): $(exe_path "$pid")" >&2
                    continue
                fi
                ;;
        esac
        printf '%s\t%s\n' "$pid" "$(ps -ww -o command= -p "$pid" 2>/dev/null)"
    done
}
