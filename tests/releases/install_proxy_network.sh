#!/bin/bash
# install.sh under the network a user in mainland China actually has.
#
# A squid proxy sits on two docker networks: `vs-open` (normal internet)
# and `vs-blocked` (--internal: no route out at all). A container on
# vs-blocked can reach the internet ONLY through the proxy — the "the
# direct network does not work, the proxy does" case. The proxy is
# announced the way the OS announces it: a stand-in `scutil` prints the
# macOS system-proxy dictionary, which is all install.sh reads.
#
#   blocked-proxy-dead     neither works → warned, nothing exported.
#   blocked-proxy-alive    direct fails, proxy works → the FULL default
#                          install (uv, Node, Claude Code, vibe-seller,
#                          Chromium + apt deps) completes through it, and
#                          the proxy's log shows the traffic.
#   open-proxy-dead        direct works, proxy dead → warned, ignored,
#                          downloads go direct.
#   open-proxy-alive       both work → the proxy is used.
#   open-proxy-slow        direct works, the proxy answers but is
#                          throttled to a crawl (squid delay pools) →
#                          rejected like a dead one, downloads go direct.
#   open-proxy-pypi-dead   direct works, the proxy reaches GitHub but
#                          refuses every package index (the reported
#                          Clash case: healthy route to GitHub, dead
#                          route to PyPI) → the proxy is exported for
#                          the rest, and the source race is won over
#                          the DIRECT path, whose host lands in
#                          no_proxy.
#
#   tests/releases/install_proxy_network.sh [case ...]   (default: all)
#
# Needs docker. Cleans up its networks and containers on exit.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
PROXY=vs-proxy
PROXY_SLOW=vs-proxy-slow
PROXY_DENY=vs-proxy-deny
IMAGE=vs-install-test
CASES=("$@")
[ ${#CASES[@]} -gt 0 ] || CASES=(
    open-proxy-dead open-proxy-alive open-proxy-slow open-proxy-pypi-dead
    blocked-proxy-dead blocked-proxy-alive
)

cleanup() {
    docker rm -f "$PROXY" "$PROXY_SLOW" "$PROXY_DENY" >/dev/null 2>&1 || true
    docker network rm vs-blocked vs-open >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

# A desktop-like Ubuntu: curl, git and sudo present, nothing else.
# Built while the network is open; the install itself runs later.
docker build -q -t "$IMAGE" - >/dev/null <<'EOF'
FROM buildpack-deps:noble-scm
RUN apt-get update -qq && apt-get install -y -qq sudo >/dev/null \
    && rm -rf /var/lib/apt/lists/*
EOF

docker network create vs-open >/dev/null
docker network create --internal vs-blocked >/dev/null
docker run -d --name "$PROXY" --network vs-open ubuntu/squid:latest >/dev/null
docker network connect vs-blocked "$PROXY"

# The throttled proxy: same squid, plus delay pools capping every
# transfer at 8 KB/s — "answers, but crawls".
SQUID_SLOW_CONF="$(mktemp)"
cat > "$SQUID_SLOW_CONF" <<'EOF'
http_port 3128
acl SSL_ports port 443
acl CONNECT method CONNECT
http_access deny CONNECT !SSL_ports
http_access allow all
delay_pools 1
delay_class 1 1
delay_parameters 1 8000/8000
delay_access 1 allow all
EOF
docker run -d --name "$PROXY_SLOW" --network vs-open \
    -v "$SQUID_SLOW_CONF:/etc/squid/squid.conf:ro" \
    ubuntu/squid:latest >/dev/null

# The index-hostile proxy: reaches everything EXCEPT the package
# indexes — the reported Clash routing (GitHub fine, PyPI dead).
SQUID_DENY_CONF="$(mktemp)"
cat > "$SQUID_DENY_CONF" <<'EOF'
http_port 3128
acl SSL_ports port 443
acl CONNECT method CONNECT
acl indexes dstdomain .pypi.org .pythonhosted.org .aliyun.com .cloud.tencent.com .tuna.tsinghua.edu.cn
http_access deny CONNECT indexes
http_access deny indexes
http_access deny CONNECT !SSL_ports
http_access allow all
EOF
docker run -d --name "$PROXY_DENY" --network vs-open \
    -v "$SQUID_DENY_CONF:/etc/squid/squid.conf:ro" \
    ubuntu/squid:latest >/dev/null

# The stand-in scutil: macOS's system-proxy dictionary for $FAKE_PROXY
# (host:port), or "all off" when it is unset.
FAKEBIN="$(mktemp -d)"
cat > "$FAKEBIN/scutil" <<'EOF'
#!/bin/sh
if [ -z "$FAKE_PROXY" ]; then
  printf '<dictionary> {\n  HTTPEnable : 0\n}\n'; exit 0
fi
h=${FAKE_PROXY%:*}; p=${FAKE_PROXY##*:}
printf '<dictionary> {\n  HTTPEnable : 1\n  HTTPProxy : %s\n  HTTPPort : %s\n  HTTPSEnable : 1\n  HTTPSProxy : %s\n  HTTPSPort : %s\n}\n' "$h" "$p" "$h" "$p"
EOF
chmod +x "$FAKEBIN/scutil"

# run <network> <fake proxy host:port or ''> <bash script>
run() {
    docker run --rm --network "$1" \
        -e FAKE_PROXY="$2" \
        -v "$REPO:/repo:ro" -v "$FAKEBIN:/fakebin:ro" \
        "$IMAGE" bash -c "export PATH=/fakebin:\$PATH; $3"
}

echo "== waiting for the proxy"
for i in $(seq 1 30); do
    if run vs-blocked '' "curl -fsS -o /dev/null --max-time 5 \
        -x http://$PROXY:3128 https://github.com"; then
        break
    fi
    [ "$i" = 30 ] && { echo "proxy never came up"; docker logs "$PROXY"; exit 1; }
    sleep 2
done

LIVE="$PROXY:3128"
SLOW="$PROXY_SLOW:3128"
DENY="$PROXY_DENY:3128"
DEAD="127.0.0.1:9"
# setup_proxy alone, then the env it left behind.
PROBE='VIBE_SELLER_INSTALL_SH_NO_MAIN=1 source /repo/install.sh
setup_proxy
echo "https_proxy=[${https_proxy:-}]"'

# grep runs on the file inside the proxy container: no pipe. Piping
# `docker exec … cat` into `grep -q` under pipefail answered "absent"
# for lines that were there — grep -q exits on the first match, the
# writer dies of SIGPIPE (141), and pipefail reports the pipeline's
# failure, more often the earlier the match sits in the log.
proxy_log_has() {
    docker exec "$PROXY" grep -qF "$1" /var/log/squid/access.log
}

fail=0
check() {  # check <case> <condition description> <command...>
    local c="$1" what="$2"; shift 2
    if "$@"; then echo "  ok   $what"; else echo "  FAIL $what"; fail=1; fi
}

for c in "${CASES[@]}"; do
    echo "== $c"
    case "$c" in
    open-proxy-dead)
        out="$(run vs-open "$DEAD" "$PROBE
            curl -fsS -o /dev/null --max-time 20 https://github.com && echo DIRECT_OK" 2>&1)" || true
        check "$c" 'warned the proxy is dead' grep -q 'not answering' <<<"$out"
        check "$c" 'exported nothing' grep -q 'https_proxy=\[\]' <<<"$out"
        check "$c" 'direct download works' grep -q DIRECT_OK <<<"$out"
        ;;
    open-proxy-alive)
        # One project's index page (~100 KB), not /simple/ — the root
        # index lists every project on PyPI (~50 MB), and pulling that
        # through the proxy in 20 s measured the runner's bandwidth,
        # not whether the download works.
        out="$(run vs-open "$LIVE" "$PROBE
            curl -fsS -o /dev/null --max-time 20 https://pypi.org/simple/pip/ && echo VIA_OK" 2>&1)" || true
        check "$c" 'proxy exported' grep -q "https_proxy=\[http://$LIVE\]" <<<"$out"
        check "$c" 'download works' grep -q VIA_OK <<<"$out"
        check "$c" 'traffic went through the proxy' proxy_log_has 'pypi.org:443'
        ;;
    open-proxy-slow)
        # Precondition: the throttled proxy is really up and moving
        # data (a bounded 16 KB read — the page itself would take half
        # a minute through the throttle) — otherwise the case below
        # passes vacuously on a squid that never started.
        if ! run vs-open '' "curl -fsS -o /dev/null -r 0-16383 \
            --max-time 8 -x http://$SLOW https://github.com" >/dev/null 2>&1; then
            echo "  FAIL precondition: the throttled proxy is not answering"
            fail=1
            continue
        fi
        echo "  ok   the throttled proxy is up"
        # It answers the port but carries 8 KB/s: the probe's bounded
        # read must reject it like a dead one.
        out="$(run vs-open "$SLOW" "$PROBE
            curl -fsS -o /dev/null --max-time 20 https://github.com && echo DIRECT_OK" 2>&1)" || true
        check "$c" 'warned the proxy is too slow' grep -q 'not answering' <<<"$out"
        check "$c" 'exported nothing' grep -q 'https_proxy=\[\]' <<<"$out"
        check "$c" 'direct download works' grep -q DIRECT_OK <<<"$out"
        ;;
    open-proxy-pypi-dead)
        # Precondition: the index-hostile proxy is up, reaches GitHub
        # and refuses the indexes — otherwise the case below proves
        # nothing about a squid that never started.
        if ! run vs-open '' "curl -fsS -o /dev/null --max-time 8 \
            -x http://$DENY https://github.com" >/dev/null 2>&1; then
            echo "  FAIL precondition: the index-hostile proxy is not answering"
            fail=1
            continue
        fi
        echo "  ok   the index-hostile proxy reaches GitHub"
        if run vs-open '' "curl -fsS -o /dev/null --max-time 8 \
            -x http://$DENY https://pypi.org/simple/pip/" >/dev/null 2>&1; then
            echo "  FAIL precondition: the index-hostile proxy serves pypi.org"
            fail=1
            continue
        fi
        echo "  ok   it refuses the package indexes"
        # The reported case: the proxy reaches GitHub (so it passes the
        # aliveness probe and is exported) but refuses every package
        # index. The source race must be won over the DIRECT path and
        # hand uv that path: the winning index's host lands in
        # no_proxy, the proxy stays for everything else.
        SRC='VIBE_SELLER_INSTALL_SH_NO_MAIN=1 source /repo/install.sh
setup_proxy
setup_package_sources
echo "IDX=[${UV_DEFAULT_INDEX:-}] NP=[${no_proxy:-}] PP=[${https_proxy:-}]"'
        out="$(run vs-open "$DENY" "$SRC" 2>&1)" || true
        check "$c" 'the proxy passed the aliveness probe' \
            grep -q "Using your system proxy" <<<"$out"
        check "$c" 'the proxy stays exported for the rest' \
            grep -q "PP=\[http://$DENY\]" <<<"$out"
        # Whichever index won the direct race (pypi.org abroad, a
        # mainland mirror here), its host — or the official index's —
        # must be named in no_proxy.
        check "$c" 'the winning index is routed around the proxy' \
            grep -Eq 'NP=\[[^]]*(pypi\.org|pythonhosted\.org|aliyun\.com|tencent\.com|tsinghua\.edu\.cn)' <<<"$out"
        ;;
    blocked-proxy-dead)
        out="$(run vs-blocked "$DEAD" "$PROBE" 2>&1)" || true
        check "$c" 'warned the proxy is dead' grep -q 'not answering' <<<"$out"
        check "$c" 'exported nothing' grep -q 'https_proxy=\[\]' <<<"$out"
        ;;
    blocked-proxy-alive)
        # Precondition: this container really has no direct route.
        if run vs-blocked '' 'curl -fsS -o /dev/null --max-time 5 https://github.com' \
            >/dev/null 2>&1; then
            echo "  FAIL precondition: vs-blocked reaches the internet directly"
            fail=1
            continue
        fi
        echo "  ok   direct network is blocked"
        log="$(mktemp)"
        if run vs-blocked "$LIVE" 'bash /repo/install.sh \
            && ~/.local/bin/vibe-seller --version' >"$log" 2>&1; then
            echo "  ok   full install completed through the proxy"
        else
            echo "  FAIL full install did not complete — last 60 lines:"
            tail -60 "$log" | sed 's/^/       /'
            fail=1
        fi
        check "$c" 'install announced the system proxy' \
            grep -q 'Using your system proxy' "$log"
        for host in github.com pypi.org registry.npmjs.org; do
            check "$c" "$host fetched through the proxy" proxy_log_has "$host:443"
        done
        ;;
    *) echo "unknown case: $c"; fail=1 ;;
    esac
done
exit "$fail"
