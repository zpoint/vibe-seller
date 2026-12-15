# Reports and downloads

When this applies: "下载昨天亚马逊的销售报告" · "导出上周的订单" ·
"把上个月的对账单导出来" · "download yesterday's sales report" ·
"export last week's orders" · "pull the monthly settlement".

What you need first (from `get_started`): at least one store whose
browser login is current. No store, or the login is stale → see
[onboard-store.md](onboard-store.md); say what is missing, offer to
fix it, and do not fabricate a report.

## Flow

**1. Pick the store.** One store → proceed. The user named one → that
one. Several stores and the request does not say which → **ask before
creating any task** ("哪家店？" / "which store?"). A report on the wrong
store is worse than one clarifying question.

**2. Create the task** (`create_task`): `store_id` plus a description
a colleague could act on — which report, over which period, what
"done" looks like. Resolve relative words yourself ("昨天" = the actual
date; do not ask the user what "yesterday" means). If the store sells
on several marketplaces and the user did not say which, name the
default in the description ("默认 US 站") rather than asking — the task
agent will ask if it truly cannot proceed. This is read-only work:
auto mode (omit `plan_mode`).

**3. Follow it.** `wait_task`, acting on each `reason`:

- `question` — if the user's request already answers it (which day,
  which report), answer it yourself; if it asks permission or money,
  relay it to the user (see
  [answering-for-the-user.md](answering-for-the-user.md)).
- `needs_operator` — a plan or an image card: unlikely here, but see
  the same reference.
- `timed_out` — call `wait_task` again; the task is still running.

**4. Get the outcome.** On `completed`: `get_task` for the result,
then `task_files(action=list)`. Read text files inline
(`action=read`, paging with `offset`); a PDF/xlsx answers with a
signed download URL — fetch it with your own tools and read it there.
Download what the user asked for and hand it over, with the task id
(the web UI shows the rich view).

**5. Report only what the files say.** Figures you did not read out of
the result or the files do not exist. If a step failed, say which part
of the report is missing.

## Ask the user when

- The store is ambiguous (step 1) — the one question worth a round
  trip.
- The task asks something the user's request does not answer and
  getting it wrong costs money or changes something.
- Extra cost or a paid report tier appears — relay, never approve.

## Offer to do it for them when

The request names a report but the store is missing or not set up:
"我可以把这家店接进来再下载——你只需要告诉我店名和用哪种浏览器。"
("I can set the store up and then download it — you only need to tell
me the store's name and which browser it uses.")

## Getting the outcome

`wait_task` → `get_task` → `task_files` (list → read or download URL →
`zip_url` for everything). Important exports the run stored on the
store stay available later in the store's task files (`read_knowledge`).

## If it fails

- `needs_user` / store login expired: relay it; the user logs in once
  in the store's browser window (the login persists). Then
  `send_message` on the SAME task to continue — `retry_task` wipes the
  workspace and everything already downloaded.
- `failed` with an error: relay the error; continue with
  `send_message` from where it stopped unless the approach itself was
  wrong.

## Example

User: "下载昨天亚马逊的销售报告"

1. `get_started` → one store (Store A), browser current.
2. `create_task(store_id=A, description="导出这家店 2026-12-14（昨天）
   的亚马逊销售报告，存成 CSV。")` → auto mode.
3. `wait_task` → `question` ("哪个站点？") — the request did not say;
   the store has US only, answer "US". `wait_task` → `terminal`,
   completed.
4. `get_task` → result; `task_files(list)` → `sales_2026-12-14.csv`;
   `task_files(read)` → relay the figures; hand over the file.
