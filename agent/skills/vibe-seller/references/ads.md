# Ads: audit, optimise, or change Amazon advertising

When this applies: "帮我开广告" · "把 widget-006 的广告预算调到 20" ·
"把 ACOS 超过 30% 的暂停掉" · "lower my ACOS" · "turn on ads for
widget-006 in AE" · "check my ad campaigns".

What you need first (from `get_started`): the store, and its Ads API
binding — `bound`, `not_bound`, or `needs_renewal` per store. Binding
is per store and Amazon-only, and only an admin can authorize or unbind
it. An unbound store still works — the task just drives the web console
instead (slower and costlier).

## Flow

**1. The Ads API binding.** Binding is optional: an agent with the
`ads_api` tool offers it when it is missing; a chat session cannot
authorize it, so it comes up there when the user asks about the API or
how to make ads work faster, and they connect it in Settings →
Integrations. A bound store reads and
changes ads through the Amazon Ads API directly — faster, stabler, and
with change history. Only an admin token can authorize; the person must
click approve on Amazon's page.

- Say (zh): "我可以帮这家店直连亚马逊广告 API——比点后台更快更稳。
  要现在开始吗？你只需要在亚马逊的授权页上点一下同意。"
- Say (en): "I can connect this store to the Amazon Ads API — faster
  and steadier than clicking through the console. Want me to start it?
  You only need to approve on Amazon's page."
- Only after the user agrees: `ads_api(action=authorize, store_id=…)`
  returns a `needs_user_action` (open the consent URL). For a store on
  an anti-detect browser the consent must open in the STORE's own
  browser — `ads_api(action=open_consent)` does that; never suggest
  opening the link in the user's everyday browser (it would authorize
  the wrong Amazon account). Then poll `ads_api(action=status)` until
  bound. A `needs_renewal` store re-authorizes the same way.
- Confirm with the user the same way before `unbind`.

**2. Create the task in plan mode.** Ads work changes the store:
`create_task(plan_mode=true)` with a description naming the store, the
marketplace (US / AE / … — the agent will not guess between a store's
sites), the period the user named, and the user's line (e.g. "ACOS 超过 30% 的给出
建议并执行"). Thresholds and standards the user has stated belong in
the task description or the store's notes (`read_knowledge` shows what
a store already records); if the user gives one, pass it through.

**3. Review the plan with the user.** `wait_task` returns
`needs_operator` at `planned`. `get_task` shows the plan; show it to
your user, then `review_plan(approve=true)` only with their go-ahead,
or `approve=false` with their words as `feedback`. Never leave a task
at `planned` — it holds an agent slot (see
[answering-for-the-user.md](answering-for-the-user.md)).

**4. Follow it to the outcome.** `wait_task` → terminal → the result
names what changed; an execute-type run also writes tables the task
lists in its files (`task_files(action=list)`). Report only what those
say.

## Ask the user when

- Authorizing, re-authorizing, or unbinding the Ads API — always.
- Approving a plan — always; this is the checkpoint where spending is
  sanctioned. A go-ahead the user gives before the plan exists (e.g.
  "the plan is fine, go ahead") is that approval: the task is still
  created in plan mode, and you approve its plan when it arrives. A plan that acts beyond what the user named (other
  campaigns, other stores) goes back with feedback, not forward.
- The user's acceptance for ACOS/spend is theirs to set, not a
  breakeven you compute.

## Getting the outcome

`wait_task` → `get_task` (result) → `task_files` when the run produced
tables. A report-only run changes nothing; say so rather than implying
it acted.

## If it fails

- `needs_user` with a dead or expired grant (the Ads service reports
  the lapse; `get_started` shows `needs_renewal`): offer the
  re-authorization (step 1). The task may meanwhile run in the browser
  path if the user prefers.
- History still syncing on a freshly bound store (the first pull takes
  about 30 minutes; real-time data is unaffected): wait — do not
  re-create the task.
- `unavailable` / rate limiting from Amazon: report and back off; do
  not re-send the same call.

## Example

User: "帮我把 widget-006 在 AE 站的广告开起来"

1. `get_started` → one store (Store A), Ads API `not_bound`.
2. Relay the offer above. User: "好".
3. `ads_api(authorize)` → relay the consent URL /
   `ads_api(open_consent)`; user approves on Amazon; `ads_api(status)`
   → bound.
4. `create_task(store_id=A, plan_mode=true, description="在 AE 站为
   widget-006 开广告：…")` → `wait_task` → `needs_operator` →
   `get_task` → show the plan → user: "可以" → `review_plan(
   approve=true)`.
5. `wait_task` → completed → relay the result; `task_files(list)` if
   the run wrote tables.
