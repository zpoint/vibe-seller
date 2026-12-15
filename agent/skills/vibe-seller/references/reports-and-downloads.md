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
then `task_files(action=list)`. When the user asked for the report or
the file, "download" means **the file on their machine** — you almost
always have a shell, so fetch each file's signed URL yourself
(`curl -o <filename> '<url>'`; `zip_url` when there are several) and
tell the user the local path. `action=read` is for reading and
analysing — quoting figures, checking what a file holds — never a
substitute for downloading. Only if you truly cannot save files: give
the user the link, say it is short-lived and must be opened now — and
do not say "已下载 / downloaded". Never claim a download that did not
happen. A PDF/xlsx can only be read after downloading it. Report
figures only from what you read.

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

`wait_task` → `get_task` → `task_files`: `list` names the files with
their signed URLs — fetching a URL with your shell is what delivers
the file ("downloaded" = it exists on the user's machine); handing
over the link instead is the fallback for a client that cannot save
files, and is not a download. `action=read` gives the content for
analysis, not delivery. Hand over the local path, with the task id
(the web UI shows the rich view). Important exports the run stored
on the store stay available later in the store's task files
(`read_knowledge`).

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
4. `get_task` → result; `task_files(list)` → `sales_2026-12-14.csv`
   with a signed URL → `curl -o sales_2026-12-14.csv '<url>'` →
   "报表已下载到 sales_2026-12-14.csv"（figures relayed from
   `task_files(read)`）。
