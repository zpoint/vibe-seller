# Troubleshooting

When this applies: a call failed, a task stalled, a login expired,
nothing seems to work.

## Reading an error

A failed tool call answers with an `isError` result whose text is one
JSON object: `code`, `message`, `recoverable`, and — when it can —
`next_step` (the call to make instead) and `retry_after_s`.

- `recoverable: true` (`bad_arguments`, `not_found`, `conflict`,
  `not_ready`): fix what the `message` names and try again. A
  `bad_arguments` call is fixed, never re-sent unchanged.
- `recoverable: false`: stop. `needs_user` — a person must act
  (a login, an approval, a consent); relay the `message` or the
  `ask_user` it names. `forbidden` — the token's role cannot do this;
  say so. `unavailable` — back off; retrying in a tight loop makes it
  worse. `loop_stopped` — the server refused an identical failing call
  you already made; change something or stop. `internal` — the tool
  itself broke (the message says which); report it, do not retry.
- Never re-send an identical call that just failed. `not_ready` waits
  `retry_after_s` seconds first.

## A task that seems stuck

- `wait_task` timed out: it means "nothing yet", not "it died". Call
  it again. Do not poll `get_task`/`get_task_log` in a tight loop —
  `wait_task` IS the follow loop.
- `queued`: waiting for a free run slot (a busy browser session, or
  the run limit); it starts on its own.
- `waiting`: parked on children or a condition; `send_message` wakes
  it — or just wait again.
- A `planned` task nobody reviews holds an agent slot; approve,
  reject or `stop_task` it.
- `failed`: read `get_task`'s error. Continue with `send_message`
  (keeps everything) unless the approach itself was wrong;
  `retry_task` wipes the transcript AND the downloaded files.

## Connection-level trouble

- 401 on every call: the token is wrong, revoked or expired — only
  the user can mint another (Settings → Integrations → API keys).
- 405 on `/api/mcp`: the URL is wrong, or the server is older than
  the MCP endpoint. The endpoint path is `/api/mcp`.
- Connection refused / TLS: wrong host or port, or the server binds
  `127.0.0.1` and the client is on another machine.
- Tools listed but every call fails: the configured URL usually has a
  wrong suffix — it must end at `/api/mcp`, no trailing slash.

## The answer that should have been a task

If you catch yourself answering an e-commerce question from your own
knowledge — sales figures, campaign state, store contents — that is
the failure this whole skill exists to prevent. The numbers live
behind the store's login; create a task and report what IT returns.
`get_started` first when you are unsure what this install can do,
`guide(topic)` for how.

## Example

`wait_task` answers `{"code": "not_ready", "recoverable": true,
"retry_after_s": 5}` (the files are not there yet):

- Wait at least 5 s, call `wait_task` again, get the terminal result.
- What NOT to do: re-send immediately, or re-send the identical call
  five times — the server answers `loop_stopped` and nothing more.
