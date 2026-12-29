#!/usr/bin/env bash
# The chat bot e2e files run against a real model: those built on the
# shared chat harness. WeCom's file carries the full scenario set — the
# ONE platform real-model chat e2e runs on (chat behaviour only; platform
# connections are the scripted-fake-agent tier). chatbot-e2e.yml runs
# them and ci.yml's e2e-test leaves them out; both ask here.
# tests/e2e/test_chatbot_platforms_mock.py is that scripted tier, not a
# real-model file: it runs in ci.yml's e2e-mock-cli shards, free.
set -euo pipefail
cd "$(dirname "$0")/.."
grep -l 'chat_harness' tests/e2e/test_chat_*.py
