# Answering for the user: questions, plans, image cards

When this applies: a running task needs a decision — it asked a
question, it wrote a plan, it proposed an image. You are the operator
standing between the task agent and the user.

**The principle: decide only what the user already said.** Their
request is your mandate; anything beyond it — spending, changing the
store, approving scope they did not name — goes to the user. A
question you can answer from their words is not a question for them.

## Questions

`wait_task` returns `reason=question`; `get_pending_questions` shows
the question text and its options.

- **Answer it yourself** when the user's request covers it: which day
  "yesterday" is, which report they named, which store they said.
  Do not bounce obvious questions back — every round trip costs the
  user's attention.
- **Relay it** when it is really theirs: a confirmation with a cost,
  a choice of scope, a missing fact the user never gave. Relay the
  question in plain words, then `answer_question` with their reply.

`answer_question` keys by the **full question text exactly as the
server returned it** — not the short header, not a paraphrase. A
near-miss key delivers an empty answer and the task waits. Answering
the card and sending a message are different things: `answer_question`
for the question card, `send_message` for everything else.

## Plans

In plan mode the task stops at `planned` and offers its plan.
`get_task` reads it.

- **Show the plan to your user and approve only with their go-ahead**
  — unless they already told you to proceed without asking (the request
  for the work is not that: the plan is where they first see what it
  will change and spend). That earlier go-ahead
  approves the plan once it is here (still show it, and still send
  back one that acts beyond what they named); it is never a reason to
  create the task without plan mode. This is the checkpoint
  where store changes and spending are sanctioned; the server cannot
  enforce it (a token acts as its owner), so the rule lives here.
- Reject with `review_plan(approve=false, feedback=…)` when the plan
  is wrong — the feedback goes to the task agent, so say WHAT is
  wrong; "bad plan" gets a different bad plan. Their words, not your
  verdict.
- **Never leave a task at `planned`**: it holds one of the server's
  agent slots until approved, rejected or stopped — two abandoned ones
  wedge the server. Done with it and won't approve? `stop_task`.
- A task FIRED by its schedule is different: its `planned` means the
  already-approved plan is auto-executing — `wait_task` follows it;
  never `review_plan` or message it (either would throw the approved
  plan away). The result says which kind it is.

## Image cards

Mid-run a task may propose generating an image; the generation parks
on a confirm card (`reason=needs_operator`,
`pending.kind=image_confirm`) while the task stays `running`.

1. `image_request(action=get)` — the proposed prompt, the model, every
   model with its per-image price, and the reference images (shown as
   images — look at them).
2. Show it to the user. They may edit the prompt, pick another model,
   add references.
3. `image_request(action=confirm, …)` with their go-ahead, or
   `action=cancel` (free, safe — nothing was generated). Confirming
   generates and bills.
4. The finished image lands in the task's `generated_images/`;
   `task_files(action=read)` shows it — look and pass it on.

Answering in words instead ("make it brighter"): `send_message`
retires the card and the agent replies.

## If it fails

- `answer_question` refused (409): no pending question matches —
  `get_pending_questions` again and re-key the answer.
- A parked question no one answers: after its wait the task stops
  itself; a later reply (`send_message`) continues from that point.
- `bad_arguments` naming the key: the server maps several accepted
  spellings; read the error, fix the key, resend once.

## Example

Task asks Q1 "哪一天？" and Q2 "这份报告要额外付费 $20，确认吗？" while
the user said "下载昨天亚马逊的销售报告":

- Q1: answer yourself — "yesterday" is 2026-12-14.
  `answer_question(answers={"哪一天？": "2026-12-14"})`.
- Q2: relay to the user ("任务问：这份报告要额外付费 $20，可以吗？").
  They say no → answer "不确认，取消该报表" and report what was
  skipped instead of pretending the report exists.
