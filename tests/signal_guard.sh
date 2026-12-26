# Sourced, through BASH_ENV, by every bash script a pytest run starts
# (tests/signal_guard.py installs it): the script may signal only what
# the run created. These functions shadow kill/pgrep/pkill, so it holds
# for the repo's real stop/reap scripts too.

# True when the run created PID: a descendant of the pytest process, or
# (a reparented orphan) a process carrying the run's marker.
_vibe_test_owns() {
    local p="$1"
    while [ -n "$p" ] && [ "$p" -gt 1 ] 2>/dev/null; do
        [ "$p" = "$VIBE_TEST_PID" ] && return 0
        p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
    done
    if [ -r "/proc/$1/environ" ]; then
        tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null
    else
        ps eww -o command= -p "$1" 2>/dev/null | tr ' ' '\n'
    fi | grep -qx "VIBE_TEST_RUN=$VIBE_TEST_RUN"
}

# A negative target is a process group: every member must be owned.
_vibe_test_may_signal() {
    local target="$1" member
    case "$target" in
        -1 | 0) return 1 ;;
        -*)
            for member in $(ps -A -o pid=,pgid= \
                | awk -v g="${target#-}" '$2 == g { print $1 }'); do
                _vibe_test_owns "$member" || return 1
            done
            return 0
            ;;
    esac
    # Nothing to protect behind a dead PID: let kill report it.
    builtin kill -0 "$target" 2>/dev/null || return 0
    _vibe_test_owns "$target"
}

kill() {
    local sig=TERM target rc=0
    case "${1:-}" in
        -0 | -l) builtin kill "$@"; return ;;
        -s) sig="$2"; shift 2 ;;
        -?*) sig="${1#-}"; shift ;;
    esac
    [ "${1:-}" = "--" ] && shift
    for target in "$@"; do
        if _vibe_test_may_signal "$target"; then
            builtin kill -s "$sig" -- "$target" || rc=1
        else
            echo "kill -$sig $target: $(ps -ww -o command= -p "${target#-}")" \
                >> "$VIBE_TEST_SIGNAL_LOG"
            rc=1
        fi
    done
    return $rc
}

# pgrep sees only the run's processes, so a reaper scanning the machine
# finds nothing else to act on.
pgrep() {
    local pid rc=1
    for pid in $(command pgrep "$@"); do
        if _vibe_test_owns "$pid"; then
            echo "$pid"
            rc=0
        fi
    done
    return $rc
}

pkill() {
    local sig=TERM pid rc=1
    case "${1:-}" in
        -TERM | -KILL | -INT | -HUP | -9 | -15) sig="${1#-}"; shift ;;
    esac
    for pid in $(pgrep "$@"); do
        kill -s "$sig" "$pid" && rc=0
    done
    return $rc
}
