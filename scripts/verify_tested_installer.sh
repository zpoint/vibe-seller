#!/usr/bin/env bash
# Fail unless an installer is byte for byte the one that was tested.
#
#   bash scripts/verify_tested_installer.sh <Setup.exe> <sha256>
set -euo pipefail
echo "tested sha256: ${2:-<none>}"
echo "$2  $1" | sha256sum --check --strict
