## Waiting for External Responses

When the next step waits hours or days on an outside party you cannot
hurry (an Amazon case reply, a listing approval, a brand registration),
end your result with a `wait-condition` block. The task then waits and
resumes with its full history when the reply arrives or the user wakes
it:

```wait-condition
reason: Sent logistics exception case FBAXXX to Amazon. Waiting for response.
keywords: FBAXXX, case response, logistics
check_strategy: email
max_wait_days: 30
check_interval_hours: 24
```

- `reason` (required) is shown to the user.
- `check_strategy`: `email` checks the synced mailboxes for the
  `keywords` every `check_interval_hours`; `manual` when no linked
  mailbox will carry the reply (a dashboard, a phone call) — the user
  wakes the task.
- After `max_wait_days` (default 30) with no reply, the task fails.
- Use the fenced block exactly as shown. A bare `wait-condition` line
  at the very end of the result followed by the same `key: value`
  lines is also read, but the fence is the reliable form; a block the
  server cannot parse is dropped and only noted as a caveat.

The person who gave you this task is not an outside party. When the next
step is their answer — an approval, a confirmation, a choice — end your
turn with the question and what they are deciding on; their reply
continues the task. A `wait-condition` there would park the task on the
outside world and start its expiry clock.
