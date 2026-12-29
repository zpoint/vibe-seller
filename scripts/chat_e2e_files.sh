#!/usr/bin/env bash
# The chat bot e2e platform files (tests/e2e/test_chat_<platform>.py):
# those built on the shared chat harness that run against a real model —
# the whole scenario set on WeCom, one smoke case on every other platform.
# chatbot-e2e.yml runs them, one leg each, and ci.yml's e2e-test leaves
# them out; both ask here. The scripted-fake-agent tier over the same
# harness (tests/e2e/test_chatbot_platforms_mock.py) is no platform file:
# it runs in ci.yml's e2e-mock-cli shards, free.
set -euo pipefail
cd "$(dirname "$0")/.."
grep -l 'chat_harness' tests/e2e/test_chat_*.py
