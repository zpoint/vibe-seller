# Schedules: "every day / every Monday / every month"

When this applies: "每天早上 9 点…" · "每周一…" · "每月 1 号…" ·
"every day at 9" · "each Monday" — any request with a time pattern.

A schedule runs a prompt on a timetable. Each fire creates a fresh
task that runs the instruction; runs keep a cursor between them (last
email read, last report date), so each fire does only the new part.

## Flow

**1. Run the thing once first** (dry run), whenever the job is new:
the same instruction as a one-off `create_task`, followed with
`wait_task`. A schedule repeats whatever the instruction says — good
or bad — so prove the instruction once where you can watch it.

**2. Write the description to stand alone.** The fired task never
sees this conversation: which store or mailbox, over which period
("昨天", "上周" — relative words are fine, each fire resolves them),
what to do, what to send where, and what to skip. The user's standards
(what counts as important, which thresholds) go in it, or in the
store's notes where the task will read them.

**3. Create it**: `create_schedule(title, description, schedule_type,
cron, …)` with the cron from the user's words — "每天早上 9 点" →
`0 9 * * *`; "每周一 8 点" → `0 8 * * 1`; "每月 1 号 9:30" →
`30 9 1 * *` — and their timezone. Scope: `store_id` for one store's
job; omitted for a cross-store job; `fanout` mode runs one task PER
store each fire (with `fanout_serial` to run them one after another
— use it when the stores share one platform login).

**Confirm once before creating** a schedule that sends to a group or
spends money, restating time, scope and what it sends — see the
offer in [email-to-chat-digest.md](email-to-chat-digest.md). For a
pure read-only job, telling the user what you created is enough.

**4. Mode.** Auto (the default): every fire runs the description
directly. Review (`review_plan: true`): a plan-only task writes a
plan, the schedule WAITS for a human approval that never expires, and
every fire then runs the approved plan. Pick review only when the user
asks to see the plan first; the plan approval itself is a human
checkpoint (get_attention lists waiting plans; show it, then
`review_schedule_plan`).

**5. Report honestly.** The result carries `plan_status`, `fires` and
`next_run` — `fires` answers "will this run?". Never call a schedule
"scheduled" while `fires` is false: a review schedule without an
approved plan never fires, and a paused one never fires either. Say
what is missing instead.

## Ask the user when

- The single pre-creation confirmation for anything that posts to a
  group or spends money (step 3).
- The user asks for a plan review — and before approving any plan on
  their behalf, always.

## Offer to do it for them when

The one-off worked and the request has a time pattern:
"要不要把它设成定时任务？每天 09:00 自动跑。" ("Want me to make this
a schedule? It would run automatically every day at 09:00.")

## Getting the outcome

To confirm a schedule fires, run it once (`run_schedule`) and follow
the task that run starts. `run_schedule` fires it now (also works
while paused — get the user's go-ahead first for a paused one) →
`wait_task` on the fired task → its result and `task_files` are that
fire's outcome. `list_schedules` shows `next_run` for the following
ones. A fire does not wait for anyone: it picks its own answers and
lists what it wanted to ask in the result's open questions — anything
that must be decided a certain way belongs in the description.

## If it fails

- `run_schedule` refused while the plan is not ready: the schedule
  needs its plan approved (or re-planned — `update_schedule(
  replan=true)` when planning failed) first.
- Editing a review schedule's description starts a NEW plan and stops
  firing until it is approved — warn the user before editing one.
- A fire is still running when the next one is due: the previous
  waiting task is cancelled automatically; no action needed.

## Example

User: "每周一早上 8 点把上周的销售汇总发到运营群"

1. Dry run: `create_task(description="汇总上周各店销售，发到运营群…")`
   → follow → the group gets one summary, the user likes it.
2. One confirmation restating: weekly Monday 08:00, all stores,
   summary → 运营群.
3. `create_schedule(title="周一销售汇总", schedule_type=cron,
   cron="0 8 * * 1", description=<the same instruction>)` — no
   `store_id` (cross-store), auto mode.
4. Tell the user the next run; offer `run_schedule` to see one now.
