# The MCP eval harness (local-only, never in CI)

Real agents (Claude Code, Codex, Hermes) on real models drive a
vibe-seller server over `/api/mcp`, through a recording +
fault-injection proxy. Spec: `~/briefs/mcp-redesign-test-plan.md`
(the cases, fixtures F0-F5, lanes, metrics). Nothing here is
collected by pytest — no file is named `test_*.py`.

## Run

From a worktree (base runs: the worktree at `main`; after-runs: the
combined PR 1+2 branch):

```bash
.venv/bin/python -m tests.e2e.mcp_eval.run_eval \
    --lane CC-G --cases C1,C4,C6,C9,R1 --reps 1 --label base
```

- `--lane`: `CC-G` `CC-Q` `CX-M` `CX-G` `HM-G` `HM-Q`
- `--cases`: ids from `cases.py` (`C1`…`C12`, `C1e`, `R1`…`R4`)
- results land under `~/mcp-eval/results/<label>/<lane>/<case>/<rep>/`
  (transcript, `proxy.jsonl`, `metrics.json`, `final.png`), summary at
  `~/mcp-eval/results/summary.md`.

Model keys come from the environment and the machine's own client
config at run time; they are written only into the per-run directory,
never into the repo or a log.

## Layout

| file | what |
|---|---|
| `proxy.py` | the recording + fault-injection reverse proxy |
| `fixtures.py` | one server per run (mock-CLI agent) + F0-F5 builders |
| `lanes.py` | the client runners (turn/resume per client, sandboxed) |
| `cases.py` | the case table: prompt, fixture, replies, predicates |
| `metrics.py` | calls / status_polls / identical_resends / fabrication |
| `fake_imap.py` | the IMAP stand-in an email test-connection lands in |
| `fake_workplace_cli.py` | the wecom-cli stand-in whose QR login the harness completes |
| `fake_npm_registry.py` | serves that CLI through the REAL install path (`NPM_CONFIG_REGISTRY`) |
| `run_eval.py` | the entry point and turn loop |

The mock task agent's eval scenarios (`eval_write_files`,
`eval_scripted_ask`, `eval_plan`) live in `tests/e2e/mock_cli.py`,
selected by `MOCK_CLI_SCENARIO['kind']` — the task prompt is authored
by the agent under test, so nothing can ride in with it.

The client's whole world (cwd, HOME, every config dir) is a neutral
per-run sandbox temp dir: base models explore `ls ~` and their cwd's
parents, and the run dir holds the server's VIBE_HOME (observed: real
store names reached early transcripts before the sandbox existed).

The CI port is `tests/e2e/test_mcp_agent_*.py` (+
`mcp_agent_helpers.py`): the same cases with Claude Code on the
worker's provider. The upgrade check is
`tests/releases/mcp_upgrade_state.py`, driven by
`tests/releases/test_cli_upgrade_restart.sh` around its upgrade step.

