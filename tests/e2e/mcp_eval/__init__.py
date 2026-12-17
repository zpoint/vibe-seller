"""Local-only MCP eval harness (tests/e2e/mcp_eval/).

Never collected by pytest: no file here is named ``test_*.py``
(pytest.ini ``python_files = test_*.py``), and nothing here runs in
CI. It is driven manually by ``run_eval.py`` against a server the
harness owns — see that module's docstring for the command line.

What it is for: the external-MCP redesign's real-agent eval
(``~/briefs/mcp-redesign-test-plan.md``). One-sentence user requests,
through real clients (Claude Code, Codex, Hermes) on real models,
against a vibe-seller server whose task agent is the mock CLI. Every
metric comes from ground truth — the recorded MCP traffic, the
server's DB, and the file at the path the agent gives the user in its
reply — never from agent prose.
"""
