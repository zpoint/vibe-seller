# Onboard a store

When this applies: "加一个店铺" · "把我的亚马逊店接进来" · "add my
Amazon store" · `get_started` shows no stores (or the user's request
needs a store this install does not have).

What you need first (from `get_started`): the store list (what exists
already), and the user's role — anyone signed in can create a store.

A store is one shop on one platform: its own browser, its own notes,
its own linked mailboxes. The browser can be a plain Chrome profile
(nothing extra needed) or a profile inside an anti-detect browser
(Ziniao and others), which needs that vendor's account first.

## Flow

**1. Ask for the two decisions** (one round, not one question at a
time):

- **Store name** — something the user will recognise in lists.
- **Browser backend** — Chrome, or an anti-detect vendor. For a vendor:
  the account credentials for `manage_ziniao_account` /
  `manage_store`'s vendor fields (write-only, like every secret), then
  pick the store's profile from the list the vendor returns. First
  use of a vendor also needs its own setup (e.g. Ziniao needs the
  BOSS account to enable developer mode — the error says so; relay
  it).

**2. Create the store**: `manage_store(action=create, name=…,
browser_backend=…, …)`. Duplicated names are refused; a store with
running tasks cannot be renamed or deleted.

**3. First login.** The first task that enters the seller console may
hit a human check (slider, SMS). The task stops and asks — relay it:
the user logs in by hand ONCE in the store's browser window, and the
login persists across tasks. Never go looking for credentials on the
machine, and never offer to type the seller password yourself; if the
user volunteers it, it goes nowhere — the login happens in the
browser window.

**4. Verify with a small read task**: "打开卖家后台首页，确认已登录，
告诉我店铺名" — `create_task` (auto mode) → `wait_task` → completed
means the store is ready for real work. Platforms and countries are
learned from tasks; do not ask the user for them.

## Ask the user when

- The two decisions in step 1 — that is all. Everything else the
  system learns from running tasks.

## Offer to do it for them when

`get_started` shows no stores and the user's request needs one:
"我可以先把店建好——你告诉我店名，浏览器用 Chrome 还是紫鸟？"
("I can set the store up first — tell me the name, and whether it
runs on Chrome or an anti-detect browser.")

## Getting the outcome

The verify task's result confirms the login; from then on create
store tasks normally (see [reports-and-downloads.md]
(reports-and-downloads.md)).

## If it fails

- Duplicate name / active-task guards: the route's error names the
  refusal — relay it.
- The vendor account cannot be reached (wrong credentials, vendor
  down): the error text is the vendor's own — relay, fix, retry.
- The login check in step 3 keeps failing: the user must finish it in
  the browser window; `send_message` on the verify task to continue
  once they have.

## Example

User: "加一个店铺，叫 acme"

1. Ask: Chrome or an anti-detect browser? User: "Chrome".
2. `manage_store(action=create, name=acme, browser_backend=chrome)` →
   store id.
3. `create_task(store_id=…, description="打开卖家后台首页，确认已登录，
   报告店铺名")` → `wait_task` → `question` (a login check appeared)
   → relay → the user logs in in the browser window → answer or
   `send_message` → completed → "acme 已接好".
