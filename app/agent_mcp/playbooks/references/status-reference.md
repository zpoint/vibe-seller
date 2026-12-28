# Status reference

Every task and plan status, what it means, and which tools are valid
in it. Generated from `app/agent_mcp/lifecycle.py` — the same table
every tool result carries — so the vocabulary here cannot drift from
what the server sends. Do not edit between the `lifecycle` markers;
run `python -m app.agent_mcp.lifecycle` to regenerate.

<!-- lifecycle:begin -->

## Status reference

Generated from `app/agent_mcp/lifecycle.py` — do not edit
between the `lifecycle` markers; run
`python -m app.agent_mcp.lifecycle` to regenerate.

What each status means, and which tools make sense in it. A
pending question overrides everything: `wait_task` returns
`reason=question`, then `get_pending_questions` →
`answer_question` — it is a flag on an active state, not a
status. A pending image proposal is the sibling flag:
the agent proposed an image and its generate call is parked
on a confirm card; `wait_task` returns
`reason=needs_operator` with `pending.kind=image_confirm`,
then `image_request` (get, then confirm or cancel).

The table shows the tools for a task with nothing running
under it. `delete_task` is also a property of the SUBTREE:
the route refuses it while any task in the tree is running
("stop them first"), so a parent with a live child is not
offered it. `task_files` leads the completed row only when
the task produced files — a completed task with no files
does not offer it.

### Task statuses

| Status | Meaning | Next tools |
| --- | --- | --- |
| `pending` | Created; it starts at once on its own (only a task that had to wait for a free run slot is "queued"). stop_task cancels it before it starts. | `wait_task, stop_task, retry_task, delete_task` |
| `queued` | Waiting for a free run slot (the store's browser session is busy); it starts by itself. stop_task cancels it before it starts. | `wait_task, stop_task, delete_task` |
| `designing` | The agent is writing a plan (read-only); it may ask a question. | `wait_task, stop_task` |
| `planned` | Plan ready — review_plan approves (executes) or rejects with feedback (revises). An unreviewed planned task holds one of the server's agent slots until it is approved, rejected or stopped — never abandon one. Sending it a message (send_message) is itself a REJECTION: the message becomes the re-plan feedback — use review_plan. | `review_plan, stop_task, delete_task` |
| `running` | The agent is executing the task; it may ask a question. | `wait_task, stop_task` |
| `waiting` | Parked on child tasks or a wake condition; send_message wakes it. | `send_message, stop_task, delete_task` |
| `completed` | Done — the result is available. send_message continues it; retry_task starts over. | `task_files, send_message, retry_task, delete_task` |
| `failed` | Errored or stopped. retry_task starts over from scratch; send_message continues it. | `send_message, retry_task, delete_task` |

A plan-only task (one authoring a schedule's plan) reads
differently at the two statuses that matter:

- `planned` — Not a normal step: this task only writes its schedule's plan and goes from designing straight to completed, and the plan then waits for the owner's approval on the schedule. A task found here holds one of the server's agent slots — never abandon one: review_plan hands the plan over, stop_task frees the slot.
- `completed` — Done — it wrote its schedule's plan; nothing was executed. The plan now waits for approval on the schedule (review_schedule_plan); asking for changes there starts a new planning run.

A task FIRED by its schedule (schedule_id set) runs the
frozen plan without a review:

- `planned` — Running its schedule's APPROVED plan — it starts on its own; wait_task follows it. The plan was approved on the schedule, so review_plan is not offered — rejecting or messaging the task would throw that approved plan away. Do not.

### Schedule plan statuses

Shown for an active schedule; a paused one fires in no plan
status.

| Plan status | Meaning | Fires? | Next tools |
| --- | --- | --- | --- |
| `none` | Auto schedule (no plan review) — every fire runs its prompt directly, on its cron unless paused. | yes | `run_schedule` |
| `planning` | Plan review is on: a plan-only task is writing the plan (wait_task on plan_task_id follows it). It cannot fire until a human approves a plan; if an earlier plan was approved, that one keeps firing meanwhile. | no (plan gate) | `wait_task, get_task` |
| `pending_approval` | The plan is written and WAITS FOR APPROVAL (proposed_plan); it cannot fire until approved. Show the plan to your user, then review_schedule_plan approves it or sends it back with their requested changes. The server never approves on its own and the wait never expires. | no (plan gate) | `review_schedule_plan` |
| `ready` | Plan approved by a human — the schedule WILL fire it on its cron (unless it is paused). review_schedule_plan with feedback revises it; the approved plan keeps firing meanwhile. | yes | `run_schedule` |
| `failed` | The planning run failed or its agent died (plan_error says why); re-plan to try again (update_schedule replan=true). It cannot fire unless an earlier plan was approved, which keeps firing. | no (plan gate) | `update_schedule` |

Review rows assume no earlier approved plan; a schedule that
has one keeps firing it while a revision is planned, waits
for approval or fails. A paused schedule resumes
(`update_schedule`) once it can fire — resuming a review
schedule with no approved plan is refused.

<!-- lifecycle:end -->
