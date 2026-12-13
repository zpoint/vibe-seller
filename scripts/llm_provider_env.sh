#!/usr/bin/env bash
# The bridge between GitHub's provider VARIABLES and provider SECRETS.
#
# Which LLM providers a CI test run may use is repository
# configuration: E2E_PROVIDER_MAP / E2E_SMOKE_PROVIDER /
# AI_TEST_PROVIDERS, comma-separated preset ids. GitHub Actions
# expressions cannot split a comma-separated variable and a step's
# env cannot loop, so no workflow can name a provider's secrets
# dynamically in one line. The workflows close that gap with a fixed
# number of generic slots and this script:
#
#   resolve <VARIABLE_NAME> <raw-value>
#     Fails (::error::) when the value is empty, splits it on commas,
#     deduplicates (first-appearance order), validates the preset-id
#     charset, uppercases the names and pads the list to SLOT_COUNT
#     entries, then prints it as a JSON array. A workflow step
#     captures that array as an output; later steps index it inside
#     secrets[format('{0}_API_KEY', fromJSON(<output>)[i])] lookups,
#     which is how a secret follows a variable-named provider.
#
#   export <raw-value>
#     The counterpart, run in a step whose env carries the
#     LLM_SLOT<i>_<FIELD> secrets: derives the same distinct provider
#     list from the same value and writes each provider's key /
#     base-url / model as {NAME}_API_KEY / {NAME}_BASE_URL /
#     {NAME}_MODEL (the naming tests/e2e/e2e_helpers.py
#     resolve_provider reads) to $GITHUB_ENV for every later step of
#     the job, so the test process sees exactly what a locally-run
#     developer would export by hand.
#
# No provider name is chosen here, and none may appear in a workflow:
# the names come from the variable, the secrets from the slot
# lookups keyed on those names. Raising SLOT_COUNT means bumping it
# here and adding one LLM_SLOT<i>_<FIELD> line per field to each
# consuming workflow — a name-free mechanical edit pinned by
# tests/unit/test_workflow_e2e_provider_keys.py.
#
# Bash 3.2 compatible (macOS local runs).

set -euo pipefail

SLOT_COUNT=6

# Distinct, first-appearance-order, lowercase preset ids from a
# comma-separated variable value. Prints one name per line; exits 1
# naming the offender on a malformed name.
distinct_providers() {
  local raw="$1" p seen=''
  local -a out=()
  local IFS=','
  read -r -a parts <<<"$raw"
  for p in ${parts[@]+"${parts[@]}"}; do
    p="${p//[[:space:]]/}"
    [ -n "$p" ] || continue
    case ",$seen," in
      *",$p,"*) continue ;;
    esac
    if ! printf '%s' "$p" | grep -Eq '^[a-z][a-z0-9_]*$'; then
      echo "::error::provider name '$p' is not a lowercase preset id" >&2
      exit 1
    fi
    out+=("$p")
    seen="${seen:+$seen,}$p"
  done
  printf '%s\n' ${out[@]+"${out[@]}"}
}

resolve() {
  local var_name="$1" raw="$2"
  if [ -z "${raw//[[:space:]]/}" ]; then
    echo "::error::repo variable $var_name is not set" >&2
    exit 1
  fi
  local names
  names="$(distinct_providers "$raw")"
  local count
  count="$(printf '%s\n' "$names" | grep -c . || true)"
  if [ "$count" -gt "$SLOT_COUNT" ]; then
    echo "::error::$var_name names $count distinct providers, but the workflows pass only $SLOT_COUNT secret slots — raise SLOT_COUNT in scripts/llm_provider_env.sh and add the slot lines" >&2
    exit 1
  fi
  local json='' i=0 upper name
  while [ "$i" -lt "$SLOT_COUNT" ]; do
    name="$(printf '%s\n' "$names" | sed -n "$((i + 1))p")"
    upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    json="${json}${json:+,}\"${upper}\""
    i=$((i + 1))
  done
  printf '[%s]\n' "$json"
}

# Write one NAME=value pair the way GitHub reads it from $GITHUB_ENV
# (multiline-safe heredoc form), or as plain output when no job env
# file is in play (local / manual use).
write_env() {
  local name="$1" value="$2"
  if [ -n "${GITHUB_ENV:-}" ]; then
    {
      printf '%s<<LLM_EOF\n' "$name"
      printf '%s\n' "$value"
      printf 'LLM_EOF\n'
    } >>"$GITHUB_ENV"
  else
    printf '%s=%s\n' "$name" "$value"
  fi
}

export_env() {
  local raw="$1"
  local names
  names="$(distinct_providers "$raw")"
  local i=0 name upper field var val api_key
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    api_key=''
    for field in API_KEY BASE_URL MODEL; do
      var="LLM_SLOT${i}_${field}"
      val="${!var:-}"
      if [ "$field" = 'API_KEY' ]; then
        api_key="$val"
      fi
      # An unset secret is simply absent (resolve_provider reads a
      # missing var as empty); a present one is exported under the
      # provider-named key the tests expect.
      [ -n "$val" ] && write_env "${upper}_${field}" "$val" || true
    done
    if [ -z "$api_key" ]; then
      echo "::warning::${upper}_API_KEY is not set — tests on $name cannot run against it" >&2
    fi
    i=$((i + 1))
  done <<<"$names"
}

case "${1:-}" in
  resolve)
    [ $# -eq 3 ] || {
      echo "usage: $0 resolve <VARIABLE_NAME> <raw-value>" >&2
      exit 2
    }
    resolve "$2" "$3"
    ;;
  export)
    [ $# -eq 2 ] || {
      echo "usage: $0 export <raw-value>" >&2
      exit 2
    }
    export_env "$2"
    ;;
  *)
    echo "usage: $0 resolve <VARIABLE_NAME> <raw-value> | export <raw-value>" >&2
    exit 2
    ;;
esac
