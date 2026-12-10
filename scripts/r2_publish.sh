#!/usr/bin/env bash
# Copy a release's Windows assets to the R2 bucket behind
# dl.vibe-sellers.com (infra/cloudflare/dl), then keep only the newest
# stable releases there.
#
#   scripts/r2_publish.sh <tag> <file>...
#
# Objects land at release/<tag>/<basename>, the path the Worker serves
# as /release/<tag>/<asset>. GitHub stays the source of truth: the
# Worker falls back to the GitHub asset for anything missing here, so a
# failed upload costs download speed, never a release.
#
# Needs R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY (an R2 API
# token with Object Read & Write on the bucket) and the aws CLI.
set -euo pipefail

BUCKET="${R2_BUCKET:-vibe-seller-releases}"
KEEP="${R2_KEEP_RELEASES:-5}"

tag="${1:?usage: r2_publish.sh <tag> <file>...}"
shift
[ "$#" -gt 0 ] || { echo "no files to publish" >&2; exit 2; }

for var in R2_ACCOUNT_ID R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY; do
    if [ -z "${!var:-}" ]; then
        echo "::warning::$var is not set; skipping the R2 copy" >&2
        exit 0
    fi
done

export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID"
export AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY"
export AWS_DEFAULT_REGION=auto
s3() {
    aws s3 --endpoint-url "https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com" "$@"
}

for f in "$@"; do
    s3 cp --only-show-errors "$f" "s3://${BUCKET}/release/${tag}/$(basename "$f")"
    echo "R2: release/${tag}/$(basename "$f")"
done

# Prune: every stable tag (vX.Y.Z) beyond the newest $KEEP. The rolling
# `nightly` prefix is overwritten in place and never pruned.
s3 ls "s3://${BUCKET}/release/" | awk '$1 == "PRE" {print $2}' \
    | sed 's:/$::' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sed 's/^v//' \
    | sort -t. -k1,1nr -k2,2nr -k3,3nr | sed 's/^/v/' \
    | tail -n +$((KEEP + 1)) \
    | while read -r old; do
        s3 rm --only-show-errors --recursive "s3://${BUCKET}/release/${old}/"
        echo "R2: pruned release/${old}/"
    done
