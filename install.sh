#!/bin/bash
set -euo pipefail

# Vibe Seller installer.
#
# Two modes:
#
#   1. Default (end users) — installs the published `vibe-seller`
#      package from PyPI via `uv tool install`, then fetches the
#      Playwright Chromium binary. The wheel ships the built frontend
#      so you get a working web UI with no clone.
#
#        curl -sSL https://dl.vibe-sellers.com/install.sh | bash
#
#   2. --dev (contributors) — clones the repo, installs system deps,
#      creates the venv, runs `uv pip install -e .`, sets up Playwright,
#      builds the frontend from source. When run via curl|bash, the
#      repo is cloned to $VIBE_SELLER_HOME (default ~/vibe-seller) and
#      this script is re-executed from inside the clone.
#
#        curl -sSL https://dl.vibe-sellers.com/install.sh | bash -s -- --dev
#
# Other flags:
#   --check-only      Check dev-mode dependencies without installing.
#                     Implies --dev (only meaningful in a clone).
#   --help, -h        Print this help and exit.

# -- Parse flags first (bootstrap behaviour depends on --dev) --
DEV=false
CHECK_ONLY=false
HELP=false
PRINT_PATH=false
TEST_PYPI=false
NIGHTLY=false
VERSION=""
# `while + shift` so we can take an argument after --version. Other
# flags stay positional-agnostic.
while [ $# -gt 0 ]; do
    case "$1" in
        --dev)         DEV=true ;;
        --check-only)  CHECK_ONLY=true; DEV=true ;;  # check-only is dev-only
        --print-path)  PRINT_PATH=true ;;  # emit the tool PATH, for start.sh
        --test-pypi)   TEST_PYPI=true ;;
        --nightly)     NIGHTLY=true ;;
        --version)     VERSION="${2:-}"; shift ;;
        --version=*)   VERSION="${1#*=}" ;;
        --help|-h)     HELP=true ;;
    esac
    shift
done
# Normalize: strip any leading `v` (so callers can pass `v0.0.1` or `0.0.1`).
VERSION="${VERSION#v}"

# -- Color output (only when interactive) --
if [[ -t 2 ]]; then
    _R=$'\033[31m' _G=$'\033[32m' _B=$'\033[34m'
    _Y=$'\033[33m' _W=$'\033[1m' _Z=$'\033[0m'
else
    _R='' _G='' _B='' _Y='' _W='' _Z=''
fi

_info()    { printf "%s==>%s %s%s\n" "$_B$_W" "$_Z$_W" "$*" "$_Z"; }
_success() { printf "%s[ok]%s %s\n" "$_G" "$_Z" "$*"; }
_warn()    { printf "%s[!]%s %s\n" "$_Y" "$_Z" "$*" >&2; }
_error()   { printf "%s[error]%s %s\n" "$_R" "$_Z" "$*" >&2; }
_check()   { command -v "$1" > /dev/null 2>&1; }

# -- System proxy: use it when it works ------------------------------
# Users in mainland China usually run a proxy client (Clash, V2Ray, …)
# and switch on the OS "system proxy". Browsers follow that setting;
# curl, uv, npm, git and Playwright do not — they read only the
# *_proxy env vars. So the browser reaches GitHub while this script
# stalls on its first download with no output. Read the OS setting,
# check that the proxy actually answers AND moves data at a usable
# speed, and only then export it for every download below. A proxy
# that fails either check is ignored, and the install goes over the
# direct network as before.
#
# "Answers" alone is not enough: a proxy client can be up while the
# network behind it is unusable, and every download below then dies
# mid-transfer (seen in the wild: a Clash whose route to GitHub was
# fine while its route to PyPI crawled at 2 KB/s). The probe reads a
# bounded block through the proxy and judges it by how fast that
# block moved. This catches a proxy that is slow for everything. A
# proxy that is fast for some sites and dead for others — per-domain
# routing, also Clash — cannot be caught by any single probe; the
# package-source race below handles that by trying every index both
# direct and through the proxy.
#
# Already-set *_proxy vars win (the user chose them). Opt out with
# VIBE_SELLER_PROXY=off.
PROXY_PROBE_URL="${VIBE_SELLER_PROXY_PROBE_URL:-https://github.com}"
PROXY_PROBE_BYTES=$((256 * 1024))   # the bounded read that measures speed
PROXY_PROBE_SMALL=$((64 * 1024))    # under this, an answer is just an answer
PROXY_PROBE_MIN_BPS=$((16 * 1024))  # a usable proxy sustains at least this

# Print the OS proxy as a URL, or nothing. macOS: `scutil --proxy`;
# Linux desktops: GNOME's setting in manual mode.
_system_proxy() {
    local out host port
    if _check scutil; then
        out="$(scutil --proxy 2>/dev/null || true)"
        _scutil_val() { awk -v k="$1" '$1 == k { print $3; exit }' <<<"$out"; }
        local kind
        for kind in HTTPS HTTP; do
            if [[ "$(_scutil_val "${kind}Enable")" == 1 ]]; then
                host="$(_scutil_val "${kind}Proxy")"
                port="$(_scutil_val "${kind}Port")"
                if [[ -n "$host" && -n "$port" ]]; then
                    printf 'http://%s:%s' "$host" "$port"
                    return 0
                fi
            fi
        done
        if [[ "$(_scutil_val SOCKSEnable)" == 1 ]]; then
            host="$(_scutil_val SOCKSProxy)"
            port="$(_scutil_val SOCKSPort)"
            if [[ -n "$host" && -n "$port" ]]; then
                printf 'socks5h://%s:%s' "$host" "$port"
                return 0
            fi
        fi
        return 0
    fi
    if _check gsettings \
        && [[ "$(gsettings get org.gnome.system.proxy mode 2>/dev/null)" \
            == "'manual'" ]]; then
        host="$(gsettings get org.gnome.system.proxy.https host \
            2>/dev/null | tr -d "'")"
        port="$(gsettings get org.gnome.system.proxy.https port \
            2>/dev/null)"
        if [[ -n "$host" && -n "$port" && "$port" != 0 ]]; then
            printf 'http://%s:%s' "$host" "$port"
        fi
    fi
    return 0
}

# True when $1 relays PROBE_PROBE_URL in time at a usable speed.
# curl prints its -w stats even when --max-time cuts the transfer, so
# a cut-off read is judged by the bytes it managed. Any HTTP answer
# proves a proxy is there; a small complete one (an error page) is
# taken at face value — its speed measures round-trip, not
# throughput. A substantial read, complete or cut off, must have
# moved at PROXY_PROBE_MIN_BPS.
_proxy_alive() {
    local out code size speed
    out="$(curl -sS -o /dev/null -x "$1" --noproxy '' --connect-timeout 5 \
        --max-time 15 -r "0-$((PROXY_PROBE_BYTES - 1))" \
        -w '%{http_code} %{size_download} %{speed_download}' \
        "$PROXY_PROBE_URL" 2>/dev/null)" || true
    read -r code size speed <<<"$out" || true
    [[ "$code" != 000 && -n "$code" ]] || return 1
    awk -v sz="${size:-0}" -v sp="${speed:-0}" \
        -v small="$PROXY_PROBE_SMALL" -v min="$PROXY_PROBE_MIN_BPS" \
        'BEGIN { exit !(sz < small || sp >= min) }'
}

setup_proxy() {
    # What _active_proxy reads back: the proxy this script's downloads
    # take, if any. Set in every branch so an unset value always means
    # "setup_proxy did not run".
    VIBE_PROXY_URL=''
    if [[ "${VIBE_SELLER_PROXY:-}" == off ]]; then
        # Same rule as the app's system_proxy: children that read the
        # OS proxy themselves (uv, pip) must go direct too.
        export NO_PROXY='*' no_proxy='*'
        return 0
    fi
    local env_proxy="${https_proxy:-${HTTPS_PROXY:-${all_proxy:-${ALL_PROXY:-}}}}"
    if [[ -n "$env_proxy" ]]; then
        _info "Using the proxy from your environment: $env_proxy"
        VIBE_PROXY_URL="$env_proxy"
        return 0
    fi
    _check curl || return 0
    local proxy
    proxy="$(_system_proxy)"
    [[ -n "$proxy" ]] || return 0
    if ! _proxy_alive "$proxy"; then
        _warn "System proxy $proxy is not answering or too slow — downloading over the direct network"
        return 0
    fi
    VIBE_PROXY_URL="$proxy"
    export https_proxy="$proxy" HTTPS_PROXY="$proxy"
    export http_proxy="$proxy" HTTP_PROXY="$proxy"
    export all_proxy="$proxy" ALL_PROXY="$proxy"
    local local_hosts='localhost,127.0.0.1,::1'
    export no_proxy="${no_proxy:+$no_proxy,}$local_hosts"
    export NO_PROXY="$no_proxy"
    _success "Using your system proxy for downloads: $proxy"
}

# The proxy the script's downloads take, if any: what setup_proxy
# decided, or — for a caller that runs without it (the test suite
# sources this file function by function) — the environment's own.
# Empty when the switch is off or none was found.
_active_proxy() {
    if [[ "${VIBE_SELLER_PROXY:-}" == off ]]; then
        return 0
    fi
    printf '%s' "${VIBE_PROXY_URL:-${https_proxy:-${HTTPS_PROXY:-${all_proxy:-${ALL_PROXY:-}}}}}"
}

# The host of a URL: scheme and any credentials off, path off.
_host_of() {
    local h="${1#*://}"
    h="${h%%/*}"
    printf '%s' "${h##*@}"
}

# -- Package sources: official or mirror, whichever is quicker --------
# setup_proxy decides the DEFAULT network path (proxy or direct); this
# decides the SOURCE — and the path per source, because they are not
# the same network. From mainland China pypi.org's file host serves
# wheels at tens of KB/s while a mainland mirror carries the same
# wheels at 10 MB/s+; abroad it is the other way round. And a
# rule-based proxy client (Clash and friends) routes per DOMAIN: the
# proxy can be the fast path to one host and a dead end for another —
# the case that broke installs was a Clash that reached GitHub
# briskly while its route to PyPI crawled at 2 KB/s, which poisoned
# every index probe and left `uv` timing out on pypi.org. Nothing is
# guessed: every candidate is timed on one small read (the pip
# project page plus the first 256 KB of a wheel it links — for
# pypi.org that second read lands on files.pythonhosted.org, the slow
# part) on EVERY path there is — direct, and through the proxy when
# one is in effect — and the quickest (source, path) pair wins. uv
# and pip are then handed both halves of that decision: the source as
# UV_DEFAULT_INDEX + PIP_INDEX_URL, the vars they read, and the path
# by naming the winning source's hosts in no_proxy when the direct
# path won while a proxy is exported (uv and pip read the *_proxy env
# themselves and would otherwise be pulled back through the proxy the
# race just rejected for those hosts). uv's managed-Python downloads
# come from GitHub by default; when npmmirror's copy of the same
# python-build-standalone releases answers quicker,
# UV_PYTHON_INSTALL_MIRROR is exported too. The installed app applies
# the same rules in app/download_sources.py.
#
# Already-set index vars win (the user chose them). Opt out with
# VIBE_SELLER_MIRROR=off. VIBE_PYPI_INDEXES / VIBE_PYTHON_BUILD_MIRRORS
# replace the candidate lists (the first entry counts as the official
# one — the test suite points them at a local fake index).

PYPI_SIMPLE="https://pypi.org/simple/"
PYPI_SOURCE_MIRRORS=(
    "https://mirrors.aliyun.com/pypi/simple/"
    "https://mirrors.cloud.tencent.com/pypi/simple/"
    "https://pypi.tuna.tsinghua.edu.cn/simple/"
)
PYTHON_BUILDS_GITHUB="https://github.com/astral-sh/python-build-standalone/releases/download"
PYTHON_BUILDS_MIRROR="https://registry.npmmirror.com/-/binary/python-build-standalone"
# A published release tag whose checksum list the python-builds probe reads.
PYTHON_BUILDS_PROBE_TAG="20251014"
SOURCE_PROBE_BYTES=262144  # 256 KB
SOURCE_PROBE_MAX_S=10

# Echo "seconds wheel-url" for one install's worth of probing *index*
# over the network path $2 ("direct", or "proxy" through
# _active_proxy), or fail when either read does. The reads: the pip
# project page, then the first bytes of a wheel that page links — the
# index's FILE host, the slow part from China (for pypi.org that is
# files.pythonhosted.org; every mirror serves files itself). Mirrors'
# pages link wheels with ../../packages/… paths on their own host;
# pypi.org links files.pythonhosted.org absolutely.
_pypi_probe_time() {
    local index="$1" path="$2" out page t href wheel tw
    local -a flags
    if [[ "$path" == direct ]]; then
        flags=(--noproxy '*')
    else
        flags=(--noproxy '' -x "$(_active_proxy)")
    fi
    out="$(curl -fsSL "${flags[@]}" --connect-timeout 5 \
        --max-time "$SOURCE_PROBE_MAX_S" -w '\n%{time_total}' \
        "${index%/}/pip/" 2>/dev/null)" || return 1
    t="${out##*$'\n'}"
    page="${out%$'\n'*}"
    href="$(printf '%s\n' "$page" \
        | grep -o 'href="[^"#]*\.whl' | tail -n1 | sed 's/^href="//')" || true
    [ -n "$href" ] || return 1
    case "$href" in
        http*) wheel="$href" ;;
        ../*) wheel="${index%simple/}${href#../../}" ;;
        *) return 1 ;;
    esac
    tw="$(curl -fsS "${flags[@]}" -r "0-$((SOURCE_PROBE_BYTES - 1))" \
        -o /dev/null --connect-timeout 5 \
        --max-time "$SOURCE_PROBE_MAX_S" -w '%{time_total}' \
        "$wheel" 2>/dev/null)" || return 1
    awk -v t="$t" -v u="$tw" -v w="$wheel" \
        'BEGIN { printf "%.3f %s", t + u, w }'
}

# Echo "<index>|<path>|<wheel-url>" for the quickest usable probe of
# the candidates, or nothing. Every candidate is probed on every
# network path there is (see the section comment above) — direct, and
# through the proxy when one is in effect. All probes run at once;
# nobody waits for the slow host's answer.
_pick_pypi_index() {
    local tmp cand path line t wheel
    local best="" best_t="" best_path="" best_wheel=""
    local -a paths=(direct)
    [[ -z "$(_active_proxy)" ]] || paths+=(proxy)
    tmp="$(mktemp -d -t vibe-seller-src-XXXXXX)"
    for cand in "$@"; do
        for path in "${paths[@]}"; do
            (
                line="$(_pypi_probe_time "$cand" "$path")" \
                    && printf '%s %s %s\n' "$line" "$cand" "$path" \
                        >> "$tmp/probes"
            ) &
        done
    done
    wait
    if [ -s "$tmp/probes" ]; then
        while read -r t wheel cand path; do
            if [ -z "$best_t" ] \
                || awk -v a="$t" -v b="$best_t" 'BEGIN { exit !(a < b) }'; then
                best="$cand" best_t="$t" best_path="$path" best_wheel="$wheel"
            fi
        done < "$tmp/probes"
    fi
    rm -rf "$tmp"
    [[ -n "$best" ]] || return 0
    printf '%s|%s|%s\n' "$best" "$best_path" "$best_wheel"
}

# npmmirror mirrors python-build-standalone; when it answers quicker
# than GitHub, uv's Python downloads go there.
_setup_python_mirror() {
    [[ -n "${UV_PYTHON_INSTALL_MIRROR:-}" ]] && return 0
    local gh="$PYTHON_BUILDS_GITHUB/$PYTHON_BUILDS_PROBE_TAG/SHA256SUMS"
    local cn="$PYTHON_BUILDS_MIRROR/$PYTHON_BUILDS_PROBE_TAG/SHA256SUMS"
    if [[ -n "${VIBE_PYTHON_BUILD_MIRRORS:-}" ]]; then
        local -a cands
        IFS=',' read -r -a cands <<< "$VIBE_PYTHON_BUILD_MIRRORS"
        [ "${#cands[@]}" -ge 2 ] || return 0
        gh="$(echo "${cands[0]}" | tr -d ' ')/$PYTHON_BUILDS_PROBE_TAG/SHA256SUMS"
        cn="$(echo "${cands[1]}" | tr -d ' ')/$PYTHON_BUILDS_PROBE_TAG/SHA256SUMS"
    fi
    local t_cn t_gh
    t_cn="$(curl -fsSL -o /dev/null --connect-timeout 5 \
        --max-time "$SOURCE_PROBE_MAX_S" -w '%{time_total}' "$cn")" \
        || return 0
    t_gh="$(curl -fsSL -o /dev/null --connect-timeout 5 \
        --max-time "$SOURCE_PROBE_MAX_S" -w '%{time_total}' "$gh")" \
        || return 0
    if awk -v a="$t_cn" -v b="$t_gh" 'BEGIN { exit !(a < b) }'; then
        export UV_PYTHON_INSTALL_MIRROR="${cn%/$PYTHON_BUILDS_PROBE_TAG/SHA256SUMS}"
        _success "Downloading uv's Pythons from $UV_PYTHON_INSTALL_MIRROR"
    fi
}

# Name $@'s URLs' hosts in no_proxy/NO_PROXY. uv and pip read the
# *_proxy env themselves, so when the source race was won over the
# direct network while a proxy is exported, the winning source's
# hosts must be named or the installers are pulled back through the
# proxy the race just rejected for them. Scoped to those hosts —
# everything else keeps the proxy.
_go_direct_for() {
    local url h existing add=""
    existing="${no_proxy:-${NO_PROXY:-}}"
    for url in "$@"; do
        [[ -n "$url" ]] || continue
        h="$(_host_of "$url")"
        [[ -n "$h" ]] || continue
        case ",$existing,$add," in *",$h,"*) continue ;; esac
        add="${add:+$add,}$h"
    done
    [[ -n "$add" ]] || return 0
    export no_proxy="${existing:+$existing,}$add"
    export NO_PROXY="$no_proxy"
}

setup_package_sources() {
    if [[ "${VIBE_SELLER_MIRROR:-}" == off ]]; then
        return 0
    fi
    # A source the user chose is used alone, unprobed.
    if [[ -n "${UV_DEFAULT_INDEX:-}${UV_INDEX_URL:-}${PIP_INDEX_URL:-}" ]]; then
        return 0
    fi
    _check curl || return 0
    local -a cands
    if [[ -n "${VIBE_PYPI_INDEXES:-}" ]]; then
        IFS=',' read -r -a cands <<< "$(echo "$VIBE_PYPI_INDEXES" | tr -d ' ')"
    else
        cands=("$PYPI_SIMPLE" "${PYPI_SOURCE_MIRRORS[@]}")
    fi
    local picked index path wheel
    picked="$(_pick_pypi_index "${cands[@]}")"
    if [[ -n "$picked" ]]; then
        index="${picked%%|*}"
        path="${picked#*|}"; path="${path%%|*}"
        wheel="${picked##*|}"
        if [[ "$index" != "${cands[0]}" ]]; then
            export UV_DEFAULT_INDEX="$index" PIP_INDEX_URL="$index"
            if [[ "$path" == direct ]]; then
                _success "Using the package index $index (direct — quickest of the probes)"
            else
                _success "Using the package index $index (through the proxy — quickest of the probes)"
            fi
        fi
        # The path that won must be the one uv and pip take: when the
        # proxy is in effect but the direct path won, route them
        # around it for this source's hosts — its own and its file
        # host (pypi.org serves wheels from files.pythonhosted.org;
        # mirrors serve files themselves).
        if [[ "$path" == direct && -n "$(_active_proxy)" ]]; then
            _go_direct_for "$index" "$wheel"
            _info "The package index is reached directly; its route through the proxy was slower or dead"
        fi
    else
        _warn "No package index answered, direct or through the proxy — the tools will try their own default"
    fi
    _setup_python_mirror
}

# -- Oldest supported OS: refuse before downloading anything ---------
# Claude Code, which runs every AI task, supports macOS 13.0+
# (https://code.claude.com/docs/en/setup#system-requirements); its
# binary is built for 13.0 and aborts on load on older macOS
# (`dyld: Symbol not found … built for Mac OS X 13.0`). Without this
# check a macOS 11 user downloaded ~400 MB and finished with an install
# whose AI features could never start. Keep in step with docs/install.md.
MACOS_MIN_MAJOR=13

check_os_version() {
    [[ "${OSTYPE:-}" == darwin* ]] || return 0
    local ver major
    ver="$(sw_vers -productVersion 2>/dev/null || true)"
    major="${ver%%.*}"
    [[ "$major" =~ ^[0-9]+$ ]] || return 0
    if (( major < MACOS_MIN_MAJOR )); then
        _error "macOS $ver is not supported — Vibe Seller needs macOS ${MACOS_MIN_MAJOR} (Ventura) or newer."
        echo "  Claude Code, which runs every AI task, does not start on older macOS." >&2
        echo "  Update macOS (System Settings → General → Software Update), then run this installer again." >&2
        echo "  Vibe Seller 需要 macOS ${MACOS_MIN_MAJOR} 或更高版本，请先升级系统（系统设置 → 通用 → 软件更新）再重新安装。" >&2
        exit 1
    fi
}

# ============================================================
# Dependency: uv
# ============================================================
# Defined before the early-run block below: the --dev bootstrap (which
# runs before main()) installs uv too, and it must get the same
# mirror-aware install end users do.
check_uv() {
    if _check uv; then
        _success "uv $(uv --version 2>/dev/null | awk '{print $2}')"
        return 0
    fi
    return 1
}

# Pin uv version. uv 0.11.x has a regression where
# `uv tool install --index-url <testpypi-url> vibe-seller==X.Y.devZ`
# claims "no version of vibe-seller==X.Y.devZ" even when the
# version is present in the simple index (--prerelease=allow and
# --refresh don't help). 0.10.4 resolves the same spec correctly.
# Bump this once a uv release fixes the regression.
UV_VERSION="0.10.4"

# The wheel-tag pattern uv publishes for this machine
# (uv-<ver>-py3-none-<tag>.whl), or '' when unknown — then the
# official installer picks instead. musl (Alpine) is left to it too:
# the manylinux wheels a tag match would pick do not run there.
_uv_wheel_plat() {
    [ -f /etc/alpine-release ] && return 0
    case "$(uname -s):$(uname -m)" in
        Darwin:arm64)      echo 'macosx_.*_arm64' ;;
        Darwin:*)          echo 'macosx_.*_x86_64' ;;
        *:arm64|*:aarch64) echo 'manylinux_.*_aarch64' ;;
        *:x86_64)          echo 'manylinux_.*_x86_64' ;;
    esac
    return 0
}

# Install uv from a PyPI mirror's wheel (the binary ships inside
# uv-<ver>-py3-none-<plat>.whl) when a mirror won the index race —
# astral.sh's installer fetches from GitHub, the host the mirror just
# beat. Best effort: any miss returns 1 and the caller falls back to
# the official installer.
_install_uv_wheel() {  # $1 = index root (…/simple/)
    local index="$1" plat page wheel_url tmp dir bin
    plat="$(_uv_wheel_plat)"
    [ -n "$plat" ] || return 1
    page="$(curl -fsSL --connect-timeout 5 --max-time 30 "${index%/}/uv/")" \
        || return 1
    wheel_url="$(printf '%s\n' "$page" \
        | grep -o "href=\"[^\"]*uv-$UV_VERSION-py3-none-[^\"]*\.whl" \
        | sed 's/^href="//' | grep -E "$plat" | sort -V | head -n1 || true)"
    [ -n "$wheel_url" ] || return 1
    case "$wheel_url" in
        http*) : ;;
        ../*) wheel_url="${index%simple/}${wheel_url#../../}" ;;
        *) return 1 ;;
    esac
    tmp="$(mktemp -d -t vibe-seller-uv-XXXXXX)"
    _info "Downloading uv $UV_VERSION from $index"
    curl -fsSL --connect-timeout 10 -o "$tmp/uv.whl" "$wheel_url" \
        || { rm -rf "$tmp"; return 1; }
    # A wheel is a zip; the binaries sit in uv-<ver>.data/scripts/.
    dir="$tmp/x"
    mkdir -p "$dir"
    if _check unzip; then
        unzip -q "$tmp/uv.whl" -d "$dir" || { rm -rf "$tmp"; return 1; }
    elif ! tar -xf "$tmp/uv.whl" -C "$dir" 2>/dev/null; then
        # bsdtar (macOS) reads zip; GNU tar does not — fall back to
        # python3's zipfile when there is a python3.
        _check python3 && python3 -m zipfile -e "$tmp/uv.whl" "$dir" \
            || { rm -rf "$tmp"; return 1; }
    fi
    bin="$dir/uv-$UV_VERSION.data/scripts/uv"
    [ -f "$bin" ] || { rm -rf "$tmp"; return 1; }
    mkdir -p "$HOME/.local/bin"
    cp "$bin" "$HOME/.local/bin/uv"
    chmod +x "$HOME/.local/bin/uv"
    if [ -f "$dir/uv-$UV_VERSION.data/scripts/uvx" ]; then
        cp "$dir/uv-$UV_VERSION.data/scripts/uvx" "$HOME/.local/bin/uvx"
        chmod +x "$HOME/.local/bin/uvx"
    fi
    rm -rf "$tmp"
    return 0
}

install_uv() {
    _info "Installing uv..."
    # When a mirror won the index race, take uv's wheel from it instead
    # of astral.sh (GitHub). Any miss falls through to the official
    # installer below.
    local index="${UV_DEFAULT_INDEX:-}"
    if [ -n "$index" ] && [ "$index" != "$PYPI_SIMPLE" ] \
        && _install_uv_wheel "$index"; then
        export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
        if _check uv; then
            _success "uv installed (from $index)"
            return 0
        fi
        _warn "uv from the mirror wheel does not run — using the official installer"
    fi
    curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | sh
    # Reload PATH so uv is available immediately
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    if ! _check uv; then
        _error "uv install succeeded but binary not found on PATH"
        _warn "Add ~/.local/bin or ~/.cargo/bin to your PATH and re-run"
        exit 1
    fi
    _success "uv installed"
}

# Not on a pure query (--print-path, --help), and not when tests source
# this file for its functions. --check-only downloads nothing and start.sh
# runs it on every boot, so it does not time the mirrors either.
if [[ "$PRINT_PATH" != true && "$HELP" != true \
    && "${VIBE_SELLER_INSTALL_SH_NO_MAIN:-}" != 1 ]]; then
    check_os_version
fi
if [[ "$PRINT_PATH" != true && "$HELP" != true && "$CHECK_ONLY" != true \
    && "${VIBE_SELLER_INSTALL_SH_NO_MAIN:-}" != 1 ]]; then
    setup_proxy
    setup_package_sources
fi

# -- Dev-mode bootstrap: clone repo if not already in one --
# Detection requires a *vibe-seller* checkout, not just any directory
# with a pyproject.toml — running `curl ... | bash` from inside an
# unrelated Python project (or `cwd` resolving there) must not be
# mistaken for an in-tree run.
_SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
SCRIPT_DIR="$(cd "$(dirname "$_SCRIPT_PATH")" 2>/dev/null && pwd)" || SCRIPT_DIR=""
_is_vibe_seller_checkout() {
    local dir="$1"
    [ -n "$dir" ] || return 1
    [ -f "$dir/pyproject.toml" ] || return 1
    [ -f "$dir/start.sh" ] || return 1
    # Confirm the project metadata identifies as vibe-seller, not a
    # different package whose script happens to share a directory.
    grep -qE '^name *= *"vibe-seller"' "$dir/pyproject.toml" 2>/dev/null
}

if [ "$DEV" = true ] && ! _is_vibe_seller_checkout "$SCRIPT_DIR"; then
    INSTALL_DIR="${VIBE_SELLER_HOME:-$HOME/vibe-seller}"
    REPO_URL="${VIBE_SELLER_REPO:-https://github.com/zpoint/vibe-seller}"

    printf "==> Vibe Seller dev bootstrap (target: %s)\n" "$INSTALL_DIR"

    if ! command -v git >/dev/null 2>&1; then
        echo "Error: git is required for --dev install. Install git and re-run." >&2
        exit 1
    fi
    if ! command -v curl >/dev/null 2>&1; then
        echo "Error: curl is required for --dev install. Install curl and re-run." >&2
        exit 1
    fi
    if ! command -v uv >/dev/null 2>&1; then
        printf "==> Installing uv (Python toolchain)\n"
        # Mirror-aware (see install_uv above): setup_package_sources has
        # already run by this point, so a mirror that won the index race
        # also serves uv's wheel.
        install_uv
    fi

    if [ -d "$INSTALL_DIR/.git" ]; then
        printf "==> Updating existing checkout at %s\n" "$INSTALL_DIR"
        git -C "$INSTALL_DIR" pull --ff-only
    elif [ -d "$INSTALL_DIR" ] && [ -n "$(ls -A "$INSTALL_DIR" 2>/dev/null)" ]; then
        # Directory exists, isn't a git repo, and isn't empty — we
        # don't know what's in it; refuse to clobber.
        echo "Error: $INSTALL_DIR exists and is not a vibe-seller checkout." >&2
        echo "  Pick a different location with VIBE_SELLER_HOME=<path>" >&2
        echo "  or move/remove $INSTALL_DIR before re-running." >&2
        exit 1
    else
        printf "==> Cloning %s into %s\n" "$REPO_URL" "$INSTALL_DIR"
        git clone "$REPO_URL" "$INSTALL_DIR"
    fi

    printf "==> Delegating to %s/install.sh\n" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
    exec bash "./install.sh" "$@"
fi

# Canonical set of bin dirs where our installers drop binaries:
# uv → ~/.local/bin or ~/.cargo/bin; node/pnpm → Homebrew's bin on
# macOS (`install_node` runs `brew install node`, and pnpm then lands in
# that node's npm prefix) or the npm prefix's bin elsewhere. Prints a
# PATH value with these prepended.
#
# SINGLE SOURCE OF TRUTH: main()'s dependency checks AND start.sh (via
# `install.sh --print-path`) prepend the *same* dirs. Without this, a
# passing `--check-only` would not guarantee the tools are runnable
# where they are used — install.sh finds uv only because it bootstraps
# this PATH internally, and that export dies with the subprocess, so a
# login shell (or start.sh) that lacks ~/.local/bin can't run uv.
#
# Homebrew's bin is load-bearing, not belt-and-braces. A non-interactive
# `ssh host './restart.sh'` gets a minimal PATH with no /opt/homebrew/bin,
# so on the project's own documented macOS deployment target the check
# reported uv/node/pnpm "missing" while the server was at that moment
# running under /opt/homebrew/bin/uv. restart.sh stops before start.sh
# checks, so that false negative took the service DOWN and left it down.
# Resolve it from `brew` when available (honours a custom prefix) and
# fall back to the two canonical locations: /opt/homebrew (Apple
# Silicon) and /usr/local (Intel).
_compute_bootstrap_path() {
    local p="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

    # Homebrew bin dirs first — see the note above. `brew --prefix` is
    # only consulted if brew already resolves; a bare command
    # substitution of a missing command exits 127, which `2>/dev/null`
    # silences but does NOT neutralize under `set -e`.
    local brew_bins=() brew_prefix=''
    if command -v brew >/dev/null 2>&1; then
        brew_prefix="$(brew --prefix 2>/dev/null || true)"
        [[ -n "$brew_prefix" ]] && brew_bins+=("$brew_prefix/bin")
    fi
    brew_bins+=(/opt/homebrew/bin /usr/local/bin)
    local d
    for d in "${brew_bins[@]}"; do
        if [[ -d "$d" && ":$p:" != *":$d:"* ]]; then
            p="$d:$p"
        fi
    done

    # Only probe npm's prefix if npm resolves under the augmented PATH.
    # Same 127-under-`set -e` reasoning as above.
    local npm_bin=''
    if PATH="$p" command -v npm >/dev/null 2>&1; then
        npm_bin="$(PATH="$p" npm config get prefix 2>/dev/null || true)/bin"
    fi
    if [[ -n "$npm_bin" && -d "$npm_bin" && ":$p:" != *":$npm_bin:"* ]]; then
        p="$npm_bin:$p"
    fi
    printf '%s' "$p"
}

# `--print-path` is a pure query used by start.sh: emit the tool PATH
# and exit before any install side effect (no clone, no sudo, no deps).
if [[ "$PRINT_PATH" == true ]]; then
    _compute_bootstrap_path
    exit 0
fi

# -- Platform detection --
OS="unknown"
ARCH="$(uname -m 2>/dev/null || echo unknown)"
IS_WSL=false

detect_platform() {
    if [[ "${OSTYPE:-}" == darwin* ]]; then
        OS="macos"
    elif [[ -n "${WSL_DISTRO_NAME:-}" ]]; then
        OS="linux"
        IS_WSL=true
    elif [[ "${OSTYPE:-}" == linux-gnu* ]]; then
        OS="linux"
    fi

    if [[ "$OS" == "unknown" ]]; then
        _error "Unsupported platform: $(uname -s 2>/dev/null || echo unknown)"
        echo "This installer supports macOS and Linux (including WSL)." >&2
        echo "For native Windows, use WSL: https://learn.microsoft.com/en-us/windows/wsl/install" >&2
        exit 1
    fi

    local label="$OS"
    if [[ "$IS_WSL" == true ]]; then
        label="WSL ($WSL_DISTRO_NAME)"
    fi
    _success "Platform: $label ($ARCH)"
}

# -- Sudo handling (one-time prompt, cached) --
is_root() {
    [[ "$(id -u)" -eq 0 ]]
}

require_sudo() {
    if [[ "$OS" != "linux" ]]; then
        return 0
    fi
    if is_root; then
        return 0
    fi
    if command -v sudo &> /dev/null; then
        if ! sudo -n true >/dev/null 2>&1; then
            _info "Administrator privileges required; enter your password"
            sudo -v
        fi
        return 0
    fi
    _error "sudo is required for system installs on Linux"
    echo "  Install sudo or re-run as root." >&2
    exit 1
}

# Run a command as root, carrying the proxy across. sudo's default
# env_reset drops *_proxy, so behind a proxy every apt/dnf call went
# direct and failed while the user-level downloads (uv, npm) worked.
# The proxy vars are passed explicitly; as root, sudo is skipped.
_sudo() {
    local envs=() v
    for v in http_proxy https_proxy all_proxy no_proxy \
        HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY; do
        if [[ -n "${!v:-}" ]]; then
            envs+=("$v=${!v}")
        fi
    done
    if is_root; then
        env ${envs[@]+"${envs[@]}"} "$@"
    else
        sudo env ${envs[@]+"${envs[@]}"} "$@"
    fi
}

# -- npm permissions (user-local prefix on Linux) --
fix_npm_permissions() {
    if [[ "$OS" != "linux" ]]; then
        return 0
    fi
    if ! _check npm; then
        return 0
    fi
    local npm_prefix
    npm_prefix="$(npm config get prefix 2>/dev/null || true)"
    if [[ -z "$npm_prefix" ]]; then
        return 0
    fi
    # Already writable — no fix needed
    if [[ -w "$npm_prefix" || -w "$npm_prefix/lib" ]]; then
        return 0
    fi
    _info "Configuring npm for user-local installs"
    mkdir -p "$HOME/.npm-global"
    npm config set prefix "$HOME/.npm-global"
    # Add to shell rc files if not already present
    # shellcheck disable=SC2016
    local path_line='export PATH="$HOME/.npm-global/bin:$PATH"'
    for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
        if [[ -f "$rc" ]] && ! grep -q ".npm-global" "$rc"; then
            echo "$path_line" >> "$rc"
            _info "Added npm-global PATH to $rc"
        fi
    done
    export PATH="$HOME/.npm-global/bin:$PATH"
    _success "npm configured for user-local installs (~/.npm-global)"
}

# -- Linux package manager detection --
_apt()    { _check apt-get; }
_brew()   { _check brew; }
_pacman() { _check pacman; }
_dnf()    { _check dnf; }
_yum()    { _check yum; }
_apk()    { _check apk; }

_apt_updated=false
_apt_update() {
    if [[ "$_apt_updated" == false ]]; then
        _sudo apt-get update -qq
        _apt_updated=true
    fi
}

_pkg_install() {
    # Install a package using the first available package manager
    local pkg="$1"
    if _apt; then
        _apt_update
        _sudo apt-get install -y -qq "$pkg"
    elif _pacman; then
        _sudo pacman -S --noconfirm "$pkg"
    elif _dnf; then
        _sudo dnf install -y -q "$pkg"
    elif _yum; then
        _sudo yum install -y -q "$pkg"
    elif _apk; then
        _sudo apk add --no-cache "$pkg"
    elif _brew; then
        brew install "$pkg"
    else
        return 1
    fi
}

print_usage() {
    cat <<'EOF'
Vibe Seller Installer

Default (end-user) mode:
  ./install.sh
  curl -sSL https://dl.vibe-sellers.com/install.sh | bash

  Installs uv (if missing), runs `uv tool install vibe-seller`, then
  fetches Playwright Chromium. After this completes, run:

      vibe-seller

  The wheel ships the built frontend, so the web UI works without a
  clone.

Dev mode (--dev):
  ./install.sh --dev
  curl -sSL https://dl.vibe-sellers.com/install.sh | bash -s -- --dev

  Installs system dependencies (curl, git, uv, node, pnpm, sqlite3,
  lsof, claude CLI), clones the repo if needed, creates ./.venv,
  runs `uv pip install -e .`, sets up Playwright, builds the frontend
  from source. For contributors.

Other flags:
  --test-pypi       Install from TestPyPI (https://test.pypi.org) instead
                    of PyPI. Used by the release pipeline to verify a
                    build before publishing to production. Dependencies
                    are still pulled from PyPI as a fallback index.
  --version <ver>   Pin to a specific version (e.g. `0.0.1` or `v0.0.1`).
                    Combine with --test-pypi to test a release candidate.
  --nightly         Install the nightly channel: the newest nightly build
                    (or stable, if a newer stable exists). `vibe-seller
                    upgrade` then keeps it on nightly; `vibe-seller
                    upgrade --stable` goes back.
  --check-only      Check dev-mode dependencies without installing.
                    Used by start.sh during local development.
  --print-path      Print the PATH (user-local tool dirs prepended)
                    and exit, without installing anything. start.sh
                    uses this so it resolves uv/pnpm exactly as the
                    dependency check did.
  --help, -h        Show this help.
EOF
}

# ============================================================
# Dependency: curl (needed by uv and node installers)
# ============================================================
check_curl() {
    if _check curl; then
        _success "curl found"
        return 0
    fi
    return 1
}

install_curl() {
    _info "Installing curl..."
    if [[ "$OS" == "macos" ]]; then
        _success "curl ships with macOS"
        return 0
    fi
    _pkg_install curl || {
        _error "Could not install curl"
        exit 1
    }
    _success "curl installed"
}

# ============================================================
# Dependency: git
# ============================================================
check_git() {
    if _check git; then
        _success "git $(git --version | awk '{print $3}')"
        return 0
    fi
    return 1
}

install_git() {
    _info "Installing git..."
    if [[ "$OS" == "macos" ]]; then
        # macOS: xcode-select provides git
        if ! xcode-select -p >/dev/null 2>&1; then
            xcode-select --install 2>/dev/null || true
            _warn "Xcode Command Line Tools installing — re-run after dialog completes"
            exit 1
        fi
    else
        _pkg_install git
    fi
    _success "git installed"
}

# ============================================================
# Dependency: node (>= 22)
# ============================================================
# pnpm@latest (v11+) imports `node:sqlite`, a built-in module added in
# Node 22. Older Node throws ERR_UNKNOWN_BUILTIN_MODULE on the very
# first `pnpm` invocation, so we require >=22 here. The apt installer
# below already pulls NodeSource setup_22.x; Homebrew is on Node 25+.
NODE_MIN_MAJOR=22

check_node() {
    if _check node; then
        local ver
        ver="$(node -v 2>/dev/null | sed 's/^v//')"
        local major
        major="$(echo "$ver" | cut -d. -f1)"
        if [[ "$major" -ge "$NODE_MIN_MAJOR" ]] 2>/dev/null; then
            _success "node v${ver}"
            return 0
        fi
        _warn "node v${ver} found but v${NODE_MIN_MAJOR}+ required"
        return 1
    fi
    return 1
}

# macOS without Homebrew (common on sellers' Macs): install the official
# Node release into ~/.local/node — no sudo, no compiler — and link its
# commands into ~/.local/bin, which _compute_bootstrap_path and start.sh
# already put on PATH. Asking the user to install Homebrew first stopped
# the install outright.
NODE_DIST_URLS=(
    "https://nodejs.org/dist"
    "https://npmmirror.com/mirrors/node"
)

_install_node_tarball() {
    local arch base name ver_dir tmp
    case "$ARCH" in
        arm64|aarch64) arch=arm64 ;;
        *) arch=x64 ;;
    esac
    tmp="$(mktemp -d -t vibe-seller-node-XXXXXX)"
    for base in "${NODE_DIST_URLS[@]}"; do
        name="$(curl -fsSL --connect-timeout 10 --max-time 30 \
            "$base/latest-v${NODE_MIN_MAJOR}.x/SHASUMS256.txt" 2>/dev/null \
            | grep -o "node-v[0-9.]*-darwin-${arch}\.tar\.gz" \
            | head -n1)" || name=""
        [[ -n "$name" ]] || continue
        _info "Downloading $name from $base"
        if curl -fSL --connect-timeout 10 \
            "$base/latest-v${NODE_MIN_MAJOR}.x/$name" -o "$tmp/$name"; then
            break
        fi
        name=""
    done
    if [[ -z "$name" ]]; then
        rm -rf "$tmp"
        _error "Could not download Node.js ${NODE_MIN_MAJOR} (tried: ${NODE_DIST_URLS[*]})"
        _warn "Install it from https://nodejs.org, then run this installer again"
        exit 1
    fi
    mkdir -p "$HOME/.local/node" "$HOME/.local/bin"
    tar -xzf "$tmp/$name" -C "$HOME/.local/node"
    rm -rf "$tmp"
    ver_dir="$HOME/.local/node/${name%.tar.gz}"
    ln -sfn "$ver_dir" "$HOME/.local/node/current"
    local b
    for b in node npm npx corepack; do
        if [[ -e "$HOME/.local/node/current/bin/$b" ]]; then
            ln -sf "$HOME/.local/node/current/bin/$b" "$HOME/.local/bin/$b"
        fi
    done
    export PATH="$HOME/.local/bin:$PATH"
}

install_node() {
    _info "Installing Node.js..."
    if [[ "$OS" == "macos" ]]; then
        if _brew; then
            brew install node
        else
            _install_node_tarball
        fi
    else
        # Linux: try NodeSource for latest LTS
        if _apt; then
            local tmpdir
            tmpdir="$(mktemp -d)"
            curl -fsSL https://deb.nodesource.com/setup_22.x -o "$tmpdir/nodesource_setup.sh"
            _sudo bash "$tmpdir/nodesource_setup.sh"
            rm -rf "$tmpdir"
            _apt_updated=true  # NodeSource setup already ran apt-get update
            # Ubuntu LTS ships nodejs 12 + libnode-dev which OWN
            # /usr/include/node/common.gypi and other paths that
            # nodejs 22 also installs. dpkg refuses to overwrite
            # files owned by another package, so the install fails
            # with "trying to overwrite ... which is also in
            # package libnode-dev". Purge the OS nodejs stack first
            # — NodeSource is the source of truth from here on.
            _sudo apt-get remove -y -qq \
                nodejs nodejs-doc libnode-dev libnode72 npm 2>/dev/null || true
            _sudo apt-get install -y -qq nodejs
        elif _pacman; then
            _sudo pacman -S --noconfirm nodejs npm
        elif _dnf; then
            _sudo dnf install -y -q nodejs
        elif _brew; then
            brew install node
        else
            _error "No supported package manager found for Node.js"
            _warn "Install manually: https://nodejs.org"
            exit 1
        fi
    fi
    _success "node installed: $(node -v 2>/dev/null)"
}

# ============================================================
# Dependency: pnpm
# ============================================================
check_pnpm() {
    if _check pnpm; then
        _success "pnpm $(pnpm --version 2>/dev/null)"
        return 0
    fi
    return 1
}

install_pnpm() {
    _info "Installing pnpm..."
    # fix_npm_permissions ensures npm global dir is user-writable on Linux
    # so we don't need sudo for npm install -g.
    #
    # We deliberately skip `corepack enable` here: it tries to symlink
    # into the corepack install's bin dir (typically `/usr/bin/` for
    # apt-installed Node), which fails with EACCES on hosts where the
    # user isn't root (e.g. self-hosted CI runners or any non-root
    # install). `npm install -g pnpm` honours the user-local prefix
    # we just configured and works without sudo on the same hosts.
    npm install -g pnpm
    # If fix_npm_permissions returned early (npm prefix already
    # writable, common when /usr/local is owned by the runner user),
    # nothing extended PATH; pnpm installed to the npm prefix's bin
    # which may not be on the caller's PATH. Add it explicitly so
    # the subsequent _check picks it up.
    local npm_bin
    npm_bin="$(npm config get prefix 2>/dev/null)/bin"
    if [[ -d "$npm_bin" && ":$PATH:" != *":$npm_bin:"* ]]; then
        export PATH="$npm_bin:$PATH"
    fi
    if ! _check pnpm; then
        _error "pnpm install failed"
        exit 1
    fi
    _success "pnpm installed: $(pnpm --version 2>/dev/null)"
}

# ============================================================
# Dependency: sqlite3
# ============================================================
check_sqlite3() {
    if _check sqlite3; then
        _success "sqlite3 $(sqlite3 --version 2>/dev/null | awk '{print $1}')"
        return 0
    fi
    return 1
}

install_sqlite3() {
    _info "Installing sqlite3..."
    if [[ "$OS" == "macos" ]]; then
        # sqlite3 ships with macOS, but just in case:
        if _brew; then
            brew install sqlite3
        else
            _warn "sqlite3 should ship with macOS — if missing, install Xcode CLT or Homebrew"
        fi
    else
        if _apt; then
            _apt_update
            _sudo apt-get install -y -qq sqlite3
        elif _pacman; then
            _sudo pacman -S --noconfirm sqlite
        elif _dnf; then
            _sudo dnf install -y -q sqlite
        elif _brew; then
            brew install sqlite3
        else
            _error "No supported package manager found for sqlite3"
            exit 1
        fi
    fi
    _success "sqlite3 installed"
}

# ============================================================
# Dependency: lsof
# ============================================================
check_lsof() {
    if _check lsof; then
        _success "lsof found"
        return 0
    fi
    return 1
}

install_lsof() {
    _info "Installing lsof..."
    if [[ "$OS" == "macos" ]]; then
        _success "lsof ships with macOS"
        return 0
    fi
    _pkg_install lsof || {
        _error "Could not install lsof"
        exit 1
    }
    _success "lsof installed"
}

# ============================================================
# Dependency: claude CLI (optional)
# ============================================================
check_claude() {
    # Specifically check for the project-local install — that's what
    # the daemon's resolve_claude_binary() prefers, and the whole
    # point of this design is that vibe-seller owns the copy it runs,
    # whatever the global claude is. Returning true on "global exists"
    # would skip install_claude() for every existing user and leave
    # them on whatever global version they happen to have. The
    # daemon's PATH fallback is a runtime safety net, NOT a signal
    # that we don't need the local install. Use VIBE_HOME for the
    # same reason — must match the daemon (see app/config.py).
    local data_dir="${VIBE_HOME:-$HOME/.vibe-seller}"
    local claude_bin="$data_dir/node_modules/.bin/claude"
    # Present is not installed: a re-run after a failed install found
    # the file, said "[ok]", and hid that it could not start. Same rule
    # as install_claude() — it has to answer --version.
    if [[ -x "$claude_bin" ]] && "$claude_bin" --version >/dev/null 2>&1; then
        _success "claude CLI found (project-local, $claude_bin)"
        return 0
    fi
    if [[ -e "$claude_bin" ]]; then
        _info "claude CLI at $claude_bin does not run — reinstalling"
    fi
    # System claude on PATH is acknowledged but does NOT satisfy the
    # check — install_claude() still runs to lay down the
    # project-local copy. Logged only as info so the user
    # understands why the install runs.
    if _check claude; then
        _info "system claude on PATH detected — installing a project-local copy alongside (does not affect global)"
    fi
    return 1
}

# The Claude Code CLI version to install: the one the code being
# installed bundles (app/bundle_pins.json). An installed release names
# the exact version its build resolved and was tested with; a --dev
# checkout says "latest" unless a CI job stamped the release's pair
# into it first (scripts/resolve_bundle_pins.py). Unreadable: "latest".
_bundled_claude_version() {
    local pins="$SCRIPT_DIR/app/bundle_pins.json" v=""
    if [[ "$DEV" == true && -n "$SCRIPT_DIR" && -f "$pins" ]]; then
        v=$(sed -n '/"claude_code"/,/}/s/.*"version": *"\([^"]*\)".*/\1/p' \
            "$pins" | head -n 1)
    elif [[ "$DEV" != true && -x "${_TOOL_PY:-}" ]]; then
        # -I: a vibe-seller checkout in the current directory (a CI
        # job's) must not shadow the installed package's manifest.
        v=$("$_TOOL_PY" -I -c \
            'from app import bundle; print(bundle.pinned_claude_version())' \
            2>/dev/null) || v=""
    fi
    [[ "$v" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || v=latest
    echo "$v"
}

# The npm registries to install Claude Code from, quickest first.
# A registry the user configured is the only one ("default": npm's own
# choice, the command unchanged). Otherwise the public registry and
# npmmirror (a mainland mirror that keeps up with it) are each timed on
# one small read; from mainland China the public one is often the slow
# one. Same rule as app/claude_cli_install.py.
NPMMIRROR_REGISTRY="https://registry.npmmirror.com/"
_claude_registries() {
    local configured
    configured="$(npm config get registry 2>/dev/null)"
    if [[ "${configured%/}" != "https://registry.npmjs.org" ]]; then
        echo default
        return
    fi
    local probe="@anthropic-ai/claude-code/latest" t_pub t_cn
    t_pub=$(curl -fsS -o /dev/null -m 10 -w '%{time_total}' \
        "https://registry.npmjs.org/$probe" 2>/dev/null) || t_pub=999
    t_cn=$(curl -fsS -o /dev/null -m 10 -w '%{time_total}' \
        "$NPMMIRROR_REGISTRY$probe" 2>/dev/null) || t_cn=999
    if awk -v a="$t_cn" -v b="$t_pub" 'BEGIN { exit !(a < b) }'; then
        echo "$NPMMIRROR_REGISTRY https://registry.npmjs.org/"
    else
        echo "https://registry.npmjs.org/ $NPMMIRROR_REGISTRY"
    fi
}

install_claude() {
    local claude_version
    claude_version="$(_bundled_claude_version)"
    _info "Installing Claude Code CLI $claude_version (project-local)..."
    if ! _check npm; then
        _warn "npm not available — skipping claude CLI install"
        return 1
    fi
    # Install Claude Code into ~/.vibe-seller/node_modules/, NOT
    # globally. The daemon resolves <VIBE_SELLER_DIR>/node_modules/.bin/
    # claude before the system PATH, so the version we install here is
    # the one every agent task uses — independent of whatever the user
    # has globally. `vibe-seller upgrade` moves it to the latest release.
    #
    # Match the daemon's resolver (VIBE_HOME — see app/config.py). If
    # this env var name drifts apart from the Python side, installer
    # and daemon disagree on the location and the project-local copy
    # silently isn't the one that runs.
    local data_dir="${VIBE_HOME:-$HOME/.vibe-seller}"
    mkdir -p "$data_dir"
    local reg ok=""
    for reg in $(_claude_registries); do
        if [[ "$reg" == default ]]; then
            npm install --prefix "$data_dir" --no-save \
                "@anthropic-ai/claude-code@$claude_version" && { ok=1; break; }
        else
            _info "Installing from $reg"
            npm install --prefix "$data_dir" --no-save --registry "$reg" \
                "@anthropic-ai/claude-code@$claude_version" && { ok=1; break; }
        fi
        _warn "npm install from $reg failed"
    done
    [[ -n "$ok" ]] || {
        _warn "Claude CLI install failed (non-fatal)"
        return 1
    }
    # npm's exit code is not the answer. The package ships a stub at
    # bin/claude.exe and its postinstall (install.cjs) puts the native
    # binary in place — and newer npm skips unapproved install scripts
    # by default and still exits 0, leaving a CLI that answers every
    # call with "claude native binary not installed". So ask the CLI
    # itself, run the package's install step when it does not answer,
    # and never report a CLI that does not run as installed. Same rule
    # as `vibe-seller upgrade` (app/claude_cli_install.py).
    local claude_bin="$data_dir/node_modules/.bin/claude"
    local claude_pkg="$data_dir/node_modules/@anthropic-ai/claude-code"
    if ! "$claude_bin" --version >/dev/null 2>&1 \
        && [[ -f "$claude_pkg/install.cjs" ]]; then
        _info "npm skipped Claude Code's install step; running it (node install.cjs)"
        (cd "$claude_pkg" && node install.cjs) || true
    fi
    if ! "$claude_bin" --version >/dev/null 2>&1; then
        _warn "Claude CLI is installed but does not run: $claude_bin"
        _warn "  run 'node install.cjs' in $claude_pkg, then start Vibe Seller"
        return 1
    fi
    _success "claude CLI installed (project-local): $("$claude_bin" --version 2>/dev/null)"
}

# ============================================================
# Playwright Chromium — download from the faster source
# ============================================================
# `playwright install chromium` fetches ~250 MB from cdn.playwright.dev,
# which is slow or unreachable from mainland China. npmmirror (Alibaba)
# mirrors the same files and is usually far faster there; elsewhere the
# official CDN tends to win. Measure both rather than guess from locale.
PLAYWRIGHT_MIRROR_HOST="https://cdn.npmmirror.com/binaries/playwright"

# The URLs `playwright install chromium` would fetch with
# PLAYWRIGHT_DOWNLOAD_HOST=$2 ('' = official CDN), one per line.
_pw_download_urls() {
    PLAYWRIGHT_DOWNLOAD_HOST="$2" "$1" install --dry-run chromium \
        2>/dev/null | awk '/Download url:/ {print $3}' | sort -u
}

# Bytes/sec fetching the first 4 MB of $1; 0 when it doesn't answer
# 200/206 in time.
_pw_probe_speed() {
    local out code speed
    out=$(curl -sL -r 0-4194303 -o /dev/null --connect-timeout 5 \
        --max-time 10 -w '%{http_code} %{speed_download}' "$1" \
        2>/dev/null) || true
    code=${out%% *}
    speed=${out##* }
    speed=${speed%%.*}
    case "$code" in
        200|206) ;;
        *) speed=0 ;;
    esac
    case "$speed" in
        ''|*[!0-9]*) speed=0 ;;
    esac
    echo "$speed"
}

# Echo the PLAYWRIGHT_DOWNLOAD_HOST to use ('' = official CDN). A source
# qualifies only if EVERY file this Playwright version would fetch is
# there — the mirror's path layout has changed across Playwright
# versions, and a half-matching mirror would fail mid-install — then
# the faster qualifying source wins. Progress goes to stderr.
_pick_playwright_host() {
    local pw="$1" host label urls u code ok speed best="" best_speed=-1
    for host in "" "$PLAYWRIGHT_MIRROR_HOST"; do
        label=${host:-cdn.playwright.dev}
        urls=$(_pw_download_urls "$pw" "$host") || urls=""
        if [ -z "$urls" ]; then
            _warn "  $label: could not list the files to download"
            continue
        fi
        ok=1
        for u in $urls; do
            code=$(curl -sIL -o /dev/null --connect-timeout 5 \
                --max-time 10 -w '%{http_code}' "$u" 2>/dev/null) \
                || code=000
            if [ "$code" != 200 ]; then
                ok=0
                break
            fi
        done
        if [ "$ok" != 1 ]; then
            _info "  $label: unavailable (HTTP $code for ${u##*/})" >&2
            continue
        fi
        speed=$(_pw_probe_speed "$(echo "$urls" | grep -m1 '/chrome-' \
            || echo "$urls" | head -n1)")
        _info "  $label: $(awk -v s="$speed" \
            'BEGIN { printf "%.1f", s / 1048576 }') MB/s" >&2
        if [ "$speed" -gt "$best_speed" ]; then
            best="$host"
            best_speed="$speed"
        fi
    done
    echo "$best"
}

# Install Playwright's Chromium (with its system libs on Linux) from the
# faster source. A PLAYWRIGHT_DOWNLOAD_HOST the user already exported
# wins, unprobed. If the mirror was picked but fails mid-install, retry
# once from the official CDN — the probe may only make an install
# faster, never break one that would have worked.
_install_playwright_chromium() {
    local pw="$1" host
    local args=(install chromium)
    # Chromium's system libraries come from apt, as root. Not via
    # `install --with-deps`: Playwright then calls sudo itself, which
    # drops the proxy (see _sudo), and behind a proxy apt fails.
    if [[ "$OS" == "linux" ]]; then
        # Playwright's own bundled node needs libatomic, which minimal
        # Ubuntu images (servers, arm64) lack — without it even
        # install-deps cannot start.
        if _apt && ! ldconfig -p 2>/dev/null | grep -q 'libatomic\.so\.1'; then
            _pkg_install libatomic1
        fi
        # As root, Python would write root-owned __pycache__ into the
        # user's tool venv, and `vibe-seller upgrade` (as the user)
        # could then never replace it.
        _sudo env PYTHONDONTWRITEBYTECODE=1 "$pw" install-deps chromium
    fi
    if [ -n "${PLAYWRIGHT_DOWNLOAD_HOST:-}" ]; then
        _info "Downloading Chromium from $PLAYWRIGHT_DOWNLOAD_HOST" \
            "(PLAYWRIGHT_DOWNLOAD_HOST)"
        "$pw" "${args[@]}"
        return
    fi
    _info "Checking which Chromium download source is faster..."
    host=$(_pick_playwright_host "$pw")
    if [ -z "$host" ]; then
        _info "Downloading Chromium from cdn.playwright.dev"
        "$pw" "${args[@]}"
        return
    fi
    _info "Downloading Chromium from $host"
    if PLAYWRIGHT_DOWNLOAD_HOST="$host" "$pw" "${args[@]}"; then
        return 0
    fi
    _warn "Download from $host failed — retrying from cdn.playwright.dev"
    "$pw" "${args[@]}"
}

# ============================================================
# Default (end-user) install path
# ============================================================
# Pulls `vibe-seller` from PyPI via `uv tool install`. The wheel ships
# the built frontend so the web UI works without a clone. Then
# downloads the Playwright Chromium binary (which ships separately
# from the Python package). Skipped if --dev is set.
# On Linux, an earlier install.sh ran `sudo playwright install-deps`
# with bytecode on, leaving root-owned __pycache__ in the tool venv;
# `uv tool install` then fails "Permission denied". Hand them back.
_reclaim_tool_dir() {
    local dir
    dir="$(uv tool dir 2>/dev/null)/vibe-seller"
    if [ -d "$dir" ] && ! is_root \
        && [ -n "$(find "$dir" ! -user "$(id -u)" -print -quit 2>/dev/null)" ]
    then
        _info "Returning root-owned files in $dir to $(id -un)"
        _sudo chown -R "$(id -u):$(id -g)" "$dir"
    fi
}

# After `uv tool install`: the claude CLI to install is the one the
# installed release was built and tested with (its bundle manifest).
_install_bundled_claude() {
    _TOOL_PY="$(uv tool dir 2>/dev/null)/vibe-seller/bin/python"
    if ! check_claude; then
        install_claude \
            || _warn "claude CLI install failed — AI agent features will not work"
    fi
}

_install_via_pip() {
    _info "Installing vibe-seller from PyPI"
    echo ""

    if ! check_curl; then
        install_curl
    fi
    if ! check_uv; then
        install_uv
    fi

    # `playwright install --with-deps` on Linux (and WSL, which we
    # detect as OS=linux) apt-installs Chromium's system libs — needs
    # sudo. macOS skips the --with-deps branch below, so no sudo
    # prompt there.
    if [[ "$OS" == "linux" ]]; then
        require_sudo
    fi

    # Runtime deps the daemon's agents need but the wheel can't ship:
    # claude CLI (the AI backend's subprocess), sqlite3 (agents query
    # per-account email DBs via `sqlite3 <path>`), node (claude CLI is
    # an npm package), lsof (vibe-seller stop). Without these,
    # `vibe-seller start` succeeds but the first agent task fails
    # with FileNotFoundError. --dev mode installs them via main()'s
    # DEPS loop; the default mode `exit 0`s before reaching that loop,
    # so the deps have to be installed here explicitly. This block
    # was dropped in an install.sh refactor that introduced a
    # half-working default install, observed as a CI verify-testpypi
    # failure on v0.0.6 (FileNotFoundError on `claude` spawn).
    if ! check_lsof; then
        install_lsof
    fi
    if ! check_sqlite3; then
        install_sqlite3
    fi
    if ! check_node; then
        install_node
    fi
    fix_npm_permissions
    _reclaim_tool_dir

    # Compose `uv tool install` args from --test-pypi / --version.
    # TestPyPI only hosts our project — pull dependencies (FastAPI,
    # uvicorn, etc.) from real PyPI via --extra-index-url so the
    # install doesn't fail on missing deps.
    if [[ "$TEST_PYPI" == true ]]; then
        # Download the wheel from TestPyPI directly and install from a
        # local file. We deliberately bypass uv's resolver here:
        #   - `--prerelease=allow` is needed for `==X.dev` pins, but
        #     leaks into transitive deps (drags apscheduler 4.0.0aN).
        #   - uv 0.10.4 + `--refresh` on Linux has been observed
        #     short-circuiting before hitting the network and claiming
        #     "no version found" 200ms in, even when the simple index
        #     clearly lists the version.
        # Installing from a wheel file sidesteps both: uv installs the
        # given file, then resolves transitive deps from default PyPI
        # (stable releases only).
        if [[ -z "$VERSION" ]]; then
            _error "--test-pypi requires --version <ver> to identify the wheel to download"
            exit 1
        fi
        _info "Source: TestPyPI (wheel download for vibe-seller==$VERSION)"
        local wheel_url tmp_wheel
        wheel_url=$(
            curl -fsS "https://test.pypi.org/pypi/vibe-seller/$VERSION/json" \
                | python3 -c "import sys,json; print(next(u['url'] for u in json.load(sys.stdin)['urls'] if u['packagetype']=='bdist_wheel'))"
        ) || { _error "couldn't find a wheel for vibe-seller==$VERSION on TestPyPI"; exit 1; }
        # Save under the wheel's REAL filename — uv reads the package
        # name/version/tags from the filename, so a mangled mktemp
        # name like `vibe-seller-kWBzRr.whl` is rejected with
        # "Must have an ABI tag".
        local tmp_dir wheel_filename tmp_wheel
        tmp_dir="$(mktemp -d -t vibe-seller-wheel-XXXXXX)"
        wheel_filename="$(basename "$wheel_url")"
        tmp_wheel="$tmp_dir/$wheel_filename"
        _info "Downloading $wheel_url"
        curl -fsSL "$wheel_url" -o "$tmp_wheel" || { _error "wheel download failed"; rm -rf "$tmp_dir"; exit 1; }
        _info "Running 'uv tool install $tmp_wheel'"
        uv tool install "$tmp_wheel"
        rm -rf "$tmp_dir"
    else
        _install_from_pypi
    fi

    _install_runtime_pieces
}

# `uv tool install` from PyPI: the stable release, a --nightly pick or
# a --version pin.
_install_from_pypi() {
    local spec="vibe-seller"
    if [[ "$NIGHTLY" == true ]]; then
        if [[ -n "$VERSION" ]]; then
            _error "--nightly picks the version itself; drop --version"
            exit 1
        fi
        # Pin the exact version rather than `--prerelease=allow`, which
        # would also let alpha builds of dependencies in (see above).
        # Same pick as `vibe-seller upgrade`: the highest stable or
        # nightly (`X.Y.Z.dev<timestamp>`) release on PyPI. Run through
        # uv's Python: a fresh machine may have no python3 on PATH, and
        # the default install never needs one.
        # dl.vibe-sellers.com (a Cloudflare cache, app/upstream.py) first,
        # PyPI itself if that fails.
        VERSION=$(
            { curl -fsS --max-time 30 https://dl.vibe-sellers.com/pypi/json \
                || curl -fsS https://pypi.org/pypi/vibe-seller/json; } \
                | uv run --no-project --quiet python -c '
import json, re, sys
rels = json.load(sys.stdin)["releases"]
def key(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:\.dev(\d{8,}))?", v)
    if not m:
        return None
    a, b, c, dev = m.groups()
    return (int(a), int(b), int(c), 0 if dev else 1, int(dev or 0))
live = [v for v, f in rels.items() if f and not all(x.get("yanked") for x in f)]
ok = [v for v in live if key(v)]
print(max(ok, key=key) if ok else "")
'
        ) || { _error "couldn't read vibe-seller releases from PyPI"; exit 1; }
        if [[ -z "$VERSION" ]]; then
            _error "no vibe-seller release found on PyPI"
            exit 1
        fi
        _info "Channel: nightly (newest: $VERSION)"
        # A stable release newer than every nightly installs unpinned:
        # uv records the requirement, and a `==` pin would freeze every
        # later `uv tool upgrade`. Nightlies must stay pinned.
        if [[ "$VERSION" != *.dev* ]]; then
            VERSION=""
        fi
    fi
    if [[ -n "$VERSION" ]]; then
        spec="vibe-seller==$VERSION"
        _info "Version pin: $VERSION"
    fi

    _info "Running 'uv tool install $spec'"
    uv tool install "$spec"
}

# What every install needs after `uv tool install`, whichever index
# the wheel came from: Chromium and the bundled claude CLI.
_install_runtime_pieces() {
    _info "Installing Playwright Chromium browser"
    # Call playwright from the tool's installed venv directly.
    # `uv tool run --from vibe-seller` would re-resolve vibe-seller
    # against the default index, which fails for --test-pypi installs
    # (vibe-seller isn't on real PyPI yet during a release-pipeline
    # verify step). Direct path skips resolution entirely — playwright
    # is already in the venv as a vibe-seller dep.
    local tool_dir
    tool_dir="$(uv tool dir 2>/dev/null)/vibe-seller"
    if [ ! -x "$tool_dir/bin/playwright" ]; then
        _error "Couldn't find $tool_dir/bin/playwright after install"
        exit 1
    fi
    _install_playwright_chromium "$tool_dir/bin/playwright"

    _install_bundled_claude

    echo ""
    _success "Vibe Seller installed!"
    cat <<EOF

Make sure ${_W}~/.local/bin${_Z} is on your PATH (uv tool puts binaries
there), then start the server with:

    ${_W}vibe-seller start${_Z}

Open ${_W}http://localhost:7777${_Z}.

Upgrade later:    ${_W}vibe-seller upgrade${_Z}
Uninstall later:  ${_W}uv tool uninstall vibe-seller${_Z}

EOF
}

# ============================================================
# Main
# ============================================================
main() {
    if [[ "$HELP" == true ]]; then
        print_usage
        exit 0
    fi

    echo ""
    if [[ "$DEV" == true ]]; then
        _info "Vibe Seller — dev dependency check"
    else
        _info "Vibe Seller — installing from PyPI"
    fi
    echo ""

    detect_platform

    # Default (end-user) path: pip install from PyPI, done.
    if [[ "$DEV" == false ]]; then
        _install_via_pip
        exit 0
    fi

    # --dev path follows: validate sudo, install system deps, set up venv.
    # On Linux, validate sudo access once upfront (cached for session)
    if [[ "$CHECK_ONLY" == false ]]; then
        require_sudo
    fi

    # Bootstrap PATH with common user-local binary dirs so check_*
    # functions find tools installed by previous runs even in
    # non-interactive shells (SSH sessions, WSL launched from Windows,
    # CI runners). start.sh applies the IDENTICAL set via `--print-path`
    # so a passing check guarantees the tools are runnable there too.
    export PATH="$(_compute_bootstrap_path)"
    # In GitHub Actions, PATH exports inside a script don't persist to
    # subsequent steps. When we find tools via the bootstrap above and skip
    # their installers (which would normally write to $GITHUB_PATH), register
    # the paths ourselves so the next step can find them.
    if [[ -n "${GITHUB_PATH:-}" ]]; then
        echo "$HOME/.local/bin" >> "$GITHUB_PATH"
        echo "$HOME/.cargo/bin" >> "$GITHUB_PATH"
        local _npm_bin=""
        if _check npm; then
            _npm_bin="$(npm config get prefix 2>/dev/null || true)/bin"
        fi
        [[ -n "$_npm_bin" && -d "$_npm_bin" ]] && echo "$_npm_bin" >> "$GITHUB_PATH"
    fi

    # Required dependencies
    local FAILED=0
    local DEPS=(curl git uv node pnpm sqlite3 lsof)

    for dep in "${DEPS[@]}"; do
        if ! "check_${dep}"; then
            if [[ "$CHECK_ONLY" == true ]]; then
                FAILED=$((FAILED + 1))
            else
                "install_${dep}"
                # Re-check after install
                if ! "check_${dep}"; then
                    _error "${dep} still not available after install attempt"
                    FAILED=$((FAILED + 1))
                fi
            fi
        fi
        # After node is available, fix npm permissions before pnpm install
        if [[ "$dep" == "node" && "$CHECK_ONLY" == false ]]; then
            fix_npm_permissions
        fi
    done

    # Optional: claude CLI
    echo ""
    if ! check_claude; then
        if [[ "$CHECK_ONLY" == true ]]; then
            _warn "claude CLI not found — AI agent features will not work"
            _warn "Install: ./install.sh (installs the project-local copy)"
        else
            _info "Claude CLI is optional (needed for AI agent features)"
            # Auto-install only if npm is available; don't prompt
            install_claude || true
        fi
    fi

    echo ""
    if [[ "$FAILED" -gt 0 ]]; then
        if [[ "$CHECK_ONLY" == true ]]; then
            _error "Missing ${FAILED} required tool(s). Run ./install.sh to install them."
        else
            _error "${FAILED} tool(s) could not be installed."
        fi
        exit 1
    fi

    # Python venv + deps (from source)
    # Override venv location: VIBE_SELLER_VENV=/path/to/venv ./install.sh
    local VENV_DIR="${VIBE_SELLER_VENV:-$SCRIPT_DIR/.venv}"
    if [[ "$CHECK_ONLY" == false && -f "$SCRIPT_DIR/pyproject.toml" ]]; then
        if ! [ -f "$VENV_DIR/bin/activate" ]; then
            _info "Creating Python virtual environment at $VENV_DIR..."
            uv venv --python ">=3.11" "$VENV_DIR"
        fi
        _info "Installing Python dependencies (editable)..."
        # shellcheck disable=SC1091
        source "$VENV_DIR/bin/activate"
        uv pip install -e "$SCRIPT_DIR" --quiet
        _success "Python deps installed — 'vibe-seller' CLI available in venv"

        # Install Playwright browser binaries (required for
        # ChromeBackend)
        if [ -f "$VENV_DIR/bin/playwright" ]; then
            _info "Installing Playwright browser binaries..."
            _install_playwright_chromium "$VENV_DIR/bin/playwright" \
                || _warn "Playwright browser install failed"
            _success "Playwright browsers installed"
        fi

        # Build the frontend bundle so the dev checkout matches what
        # `pip install vibe-seller` ships (a wheel with prebuilt
        # static assets under app/static/). README documents
        # `./install.sh --dev` as the line that does this; start.sh's
        # own pnpm-build step then becomes a no-op until a source
        # file changes. Only runs when pnpm is on PATH (it should be
        # — installed in the DEPS loop above).
        if [ -f "$SCRIPT_DIR/frontend/package.json" ] \
            && _check pnpm; then
            _info "Building frontend (pnpm build → frontend/dist/)..."
            (cd "$SCRIPT_DIR/frontend" \
                && pnpm install --frozen-lockfile \
                && pnpm build) \
                || _warn "Frontend build failed — start.sh will retry"
        fi
    elif [[ "$CHECK_ONLY" == true && -f "$SCRIPT_DIR/pyproject.toml" ]]; then
        if [ -f "$VENV_DIR/bin/vibe-seller" ]; then
            _success "vibe-seller CLI registered"
        else
            _warn "Python venv not set up — run ./install.sh to create it"
        fi
    fi

    _success "All required dependencies are installed!"
    echo ""
}

# Tests source this file for its functions without running the installer.
if [[ "${VIBE_SELLER_INSTALL_SH_NO_MAIN:-}" != 1 ]]; then
    main
fi
