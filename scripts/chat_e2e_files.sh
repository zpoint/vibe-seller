#!/usr/bin/env bash
# The chat bot e2e files (tests/e2e/test_chat_<platform>.py): those built on
# the shared chat harness. chatbot-e2e.yml runs them, one leg each, and
# ci.yml's e2e-test leaves them out; both ask here.
set -euo pipefail
cd "$(dirname "$0")/.."
grep -l 'chat_harness' tests/e2e/test_*.py
