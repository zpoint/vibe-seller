# Frontend

React 19 + TypeScript + Vite 7 + Tailwind CSS 4 SPA with bilingual (EN/ZH) support via react-i18next.

## Component Architecture

The frontend follows a component-based architecture with clear separation of concerns:

```
src/
  types.ts                    # All shared interfaces + AppView type
  api.ts                      # Fetch wrapper (get/post/put/patch/del)
  App.tsx                     # State management + layout shell (~280 lines)
  components/
    ProfileModal.tsx          # AI profile CRUD modal
    LoginPage.tsx             # Auth login form
    Sidebar.tsx               # Left sidebar: nav tabs, store list, workspace tree
    CreateTaskModal.tsx       # Task creation modal with file attachments
    CreateScheduleModal.tsx   # Schedule creation modal; wraps ScheduleForm + ScheduleAdvanced (all-stores only), prefills timezone from /api/settings
    EditScheduleModal.tsx     # Schedule edit modal; wraps ScheduleForm, PUTs /api/schedules/:id
    ScheduleForm.tsx          # Shared controlled form for create/edit (one prompt box — the title is derived server-side, cadence, hour/minute selects, timezone, the ModeSwitch)
    ScheduleAdvanced.tsx      # Collapsed "Advanced" block of an all-stores schedule: "One task for each store" (phase_mode fanout) and, only under it, "Run in order" (fanout_serial); edit shows the fanout locked
    ModeSwitch.tsx            # THE Auto / Review switch + its one-line hint (runMode.* strings) — the task footer, Settings → task defaults and the schedule form all render it
    TimezoneSelect.tsx        # Native <select> backed by Intl.supportedValuesOf('timeZone') (no hardcoded list)
    QuestionBanner.tsx        # Agent question card: one pick per question, several for a `multiSelect` one (picks + typed text sent joined, `A, B, text`); once answered it is drawn as the answer card, and only a question replied to in chat instead keeps a summary line
    AttentionBanner.tsx       # ONE top bar: replies > planner questions > task plans > schedule plans > expired workplace authorizations (opens Settings → Integrations at the platform row) > expired custom MCP authorizations (`useMcpAttention`; opens the custom MCP card). The last two are for admins only
    AdsRunWorkspaceCards.tsx  # The ads workspace's cards on a task, placed under the reply of the turn that opened them; "Open list" mints a one-time link on the click
    AdsExecuteReturn.tsx      # Back from the ads workspace's 执行: posts the go-ahead into the task once and takes the params off the URL
    settings/McpSignInBox.tsx # The sign-in step of the custom MCP card: Authorize, waiting for the vendor's page, and what went wrong
    settings/AdsWorkspacePanel.tsx  # Settings → Integrations: the ads workspace card, with its own switch, after the Ads API card
    markdown/
      AppMarkdown.tsx         # The ONLY markdown renderer (ESLint refuses react-markdown elsewhere): shared remark/rehype plugins + MarkdownTable
      MarkdownTable.tsx       # Every markdown table: its own sideways scroll box; on hover full screen / copy (TSV) / download Excel
    ui/
      StatusBadge.tsx         # Task status pill
      CollapsibleSection.tsx  # Collapsible markdown section
      LanguageSwitcher.tsx    # EN/ZH toggle button
      CloudTag.tsx            # "Cloud" tag beside a card's title: a service Vibe Seller hosts (said in its tooltip)
      Tooltip.tsx             # Hover/focus tooltip; role=tooltip + aria-describedby, no duplicate accessible name
      DocsHelpLink.tsx        # Error/help links + integration-card DocsIconButton
      WsFileItem.tsx          # Workspace file tree item
      index.ts                # Barrel re-export
    conversation/
      ConversationStream.tsx  # Scrollable conversation timeline; folds each run of consecutive thinking + tool calls into one ActivityGroup at render time
      SubtaskList.tsx         # A parent's sub-tasks in the task header: a heading with a count per state, the first 3 rows, and "Show all N"
      PlanCard.tsx            # Plan card with confirm/request-changes buttons; full only while awaiting confirmation, else one expandable line; superseded versions are a thin marker
      MessageBubble.tsx       # Single agent or user message bubble (user attachments → AttachmentThumbs; answers to an agent's questions → AnswerBubble: each question, then its answer — a live answer is its own `answer` row, a parked one the user's resumed turn)
      AttachmentThumbs.tsx    # Thumbnails / PDF chips for a user message's `![name](url)` attachments
      NoticeBanner.tsx        # Backend-authored transcript notice (role `notice`): images the model cannot see, environment preparation (env_downloading / env_partial), the ad-apply list (an assistant row behind a machine marker, lib/adApply.ts); `ads_auth` renders nothing here — AdsAuthTaskNote shows it under the task title, worded live from GET /api/ads/attention
      TaskStartCard.tsx       # Plan-mode opening message card (title, collapsible details, create-time attachments)
      ExecutionSeparator.tsx  # Visual divider between plan and execution phases
      ToolCallCard.tsx        # ActivityGroup: one summary line per run ("Read notes.md, called the Ads API 2 times"), a live label on the in-flight run ("Running …", "Waiting for your answer"), expanding to purpose-named rows + thoughts; ToolCallLine for a lone call
      ThinkingBlock.tsx       # A lone thought: "Thinking..." + preview while streaming, its first line as narration once finished; WorkingIndicator fallback
  views/
    TasksView.tsx             # Task list + task detail + agent session
    WorkspaceView.tsx         # File editor + history viewer
    WorkspaceAssistantView.tsx  # Workspace AI chat interface
    SettingsView.tsx          # Stores, general, AI, email, account, integrations, remote control tabs (delegates to components/settings/*Panel.tsx)
  lib/
    activity.ts               # Plain-language names for the agent's steps (pure): describeStep, summarizeRun, buildRows, liveLabel; Vibe Seller tools named by what they do (Ads API, email, result…); zh/en strings under `activity.*`
    vendorText.ts             # The ONE vendor-first text chain (camelCase + vendorText): a vendor's own override, else the shared browserVendor.* key with {{vendor}} interpolated — with a context ('form' names the store form's buttons, 'task' may only name Retry), shared by the settings vendor panel and the task error banner
    userContent.ts            # parseUserContent: split a stored user message into text + attachments (app/attachment_markdown.py encoding)
    notice.ts                 # parseNotice: the JSON body of a `notice` transcript row (kinds from `app/ai/unseen_images.py` and the launch/hook environment notices)
    adApply.ts                # parseAdApply: the machine marker on the assistant row an executing ad task writes (`app/routers/tasks_ad_declaration.py` `_with_approval`) — the heading words in the UI's language, the English text below the marker stays for the agent
    adsRunWorkspace.ts        # The cards' types, their place in the conversation, the link request and the 执行 return
    markdownPlugins.ts        # REMARK_PLUGINS (GFM) + REHYPE_PLUGINS (marks long table cells so they wrap); imported only by AppMarkdown
    tableData.ts              # A rendered table's cells → TSV / sheet rows (plain numbers become numbers) / a download name from the heading above it
    answerBubble.ts           # parseAnswerBubble: a user turn of `Q:` / `A:` pairs, the answers to an agent's questions, live (role `answer`) or parked (the user's turn) (app/question_park.py answered_lines); anything else is an ordinary message
  hooks/
    useSSE.ts                 # SSE event listener hook
    useUpdateFlow.ts          # the in-app update UI state (poll + modal + restart)
    useRunWorkspaceCards.ts   # A task's ads workspace cards, re-read on `ads_run_workspace` and on focus
    useMcpSignIn.ts           # One custom MCP sign-in: start, open the vendor's page, poll until it ends, cancel
    useIntegrationAttention.ts  # Expired workplace platforms (`useIntegrationAttention`) and custom MCP servers (`useMcpAttention`) for the top bar
    useScrollIntoViewOnHash.ts  # Brings the section a link names into view and keeps it there up to 3 s while the sections above load; the user's own scroll ends it
    useAdsWorkspaceEnabled.ts # Whether the ads workspace is on (sidebar entry, cards)
```

### Layout (three panels)

```
┌──────────┬──────────────┬─────────────────────────┐
│  Sidebar │  Task List   │   Task Detail           │
│  (nav +  │  + Chat      │   Conversation View     │
│  stores) │  (320px)     │   (flex-1)              │
│  (264px) │              │                         │
└──────────┴──────────────┴─────────────────────────┘
```

1. **Left sidebar** (`Sidebar.tsx`): Nav tabs (Tasks, Workspace, Settings), store list, workspace file tree
2. **Middle panel**: Task list for selected context + chat input
3. **Right panel**: Conversation-first task detail — a unified scrollable timeline in which each run of the agent's thinking + tool calls folds into one line saying what was done (expand for the steps), with each plan version (via `PlanCard`) at the point it was written and an `ExecutionSeparator` right after the current plan, between the agent/user messages (via `MessageBubble`), with a chat input at the bottom. A plan is shown in full only while it waits for the user's confirmation (`awaitsPlanReview` in `lib/taskBadge.ts`: status `planned`, review mode, not plan-only, and neither `plan_approved_at` nor `started_at`); otherwise it is one line (`Plan v2 · Plan updated · Revised from v1 · View plan ›`) the user can open and hide. A turn whose `result` is empty (a turn-end signal with nothing to say) draws no result card. Only the latest result card is open by default; an earlier turn's report is one line (`Result · <its first heading> · Show ›`, `ResultCard`) the user can open and hide, and a click pins that choice. The files a turn handed over (`role='files'`, `TurnFilesSection`) are part of its answer: `appendTurnFiles` joins them to that turn's result item, and they show inside its result card under the report (a folded card reads `<title> · N files`); a turn with files but no result text gets a card of files alone. The declared report (`result_file`, marked `report`) is left out: it IS the card's text, rendered in full, so listing it again showed the same report twice; when it is the turn's only file the card has no files section at all (it stays downloadable with the task's working files). Files show in one style whatever their count: a list of rows (a lazy-loaded thumbnail or type badge, name, size and download), and only a turn's lone file has its preview open under its row (`SingleFile`) — an image thumbnail in a fixed 16:10 box (click for full size; Escape or a click closes it), a folded markdown preview, a CSV/TSV's or a workbook's first sheet's first 20 rows (SheetJS, loaded with the first workbook; over 5 MB download-only), a PDF's first page drawn by pdf.js (loaded with the first PDF, never the browser's viewer; over 15 MB download-only) or a text file's first lines. Heavy types (pptx, docx, zip, …) are a compact download-only card. A turn of several files previews none of them inline (a mix of previews reads as clutter): its list shows the first five in the agent's order, the rest behind `295 more files ›` (the open list scrolls inside the card), with `Download this turn (ZIP)` in its header. A listed file that has a preview opens it in a popup (`PreviewDialog`, the same card a lone file shows) on a click anywhere on its row but the download; Escape, a click outside or × closes it, and an Escape meant for a full-size image inside closes only that. A row with no preview (pptx, zip, …) does nothing on a click. A file that is gone shows "No longer available". A finished task's working files are a thin divider line under the answers, not a card (`N files the AI made while working ›`), folded until opened; the ZIP download appears with the list. Header shows step progress bar (`Step 2/5 ●●○○○`) clickable to scroll to plan. A parent's sub-tasks (`SubtaskList`) sit in the header under a heading that always shows a count per state (`Subtasks (12) · Completed 10 · Failed 2`); the first 3 show, and `Show all 12` lists every one and `Show less` goes back, so a long all-stores run does not squeeze the conversation unless asked to. Both the header counter and the PlanCard step list use `TodoWrite` items as the single source of truth for step progress.

## Views

- **TasksView**: Sub-tabs (One-time / Scheduled / Patrol), task list, conversation-first task detail rendered via `ConversationStream`
- **WorkspaceView**: File editor for knowledge/skills files, file history viewer
- **WorkspaceAssistantView**: AI chat for workspace organization (the "AI Chat" side of the header switch; Workspace opens on "Files")
- **SettingsView**: Tabbed settings — Stores, General (cross-cutting defaults: default execution mode [the shared `ModeSwitch`], task retention, max concurrency, default schedule timezone via `TimezoneSelect`, telemetry opt-out), AI (backend status + AI profiles), Email (email accounts), Account (auth toggle, profile, password, users), Remote Control (`ChatChannelsPanel.tsx` — the bots the user chats with: connect, state, account linking, then `WebAccessPoll.tsx` — the one-time web-access interest poll below them, hidden once the account has answered or telemetry is off; `/settings/remote-control`), Integrations (API keys first — `ApiTokensPanel.tsx`, personal API keys for external agents: list, mint with a name and expiry [never by default], revoke behind a confirm; the plaintext is shown once, in `ApiTokenCreatedModal.tsx`, next to copy-paste configs for Claude Code / Codex / WorkBuddy / DSH / Qoder / Hermes Agent / Pi built by `lib/apiTokenSnippets.ts` — then Google Workspace toggle with prereq check, chat bots (WeCom/DingTalk/Feishu/Slack, `ChatBotSection.tsx` — live platform badge from `/api/chat-bots/platforms`, and a per-platform security section built ONLY from the registry's `security_options`/`security_required`: DingTalk requires at least one of 加签 / 自定义关键词 / IP 地址段, Feishu offers the same three all-optional, WeCom/Slack show none — each ticked option reveals its own field; the edit form holds the server's MASKS for the webhook URL + secret — untouched means keep, typing a new value replaces — and admins get Show/Copy buttons via `SecretReveal.tsx` → `POST /api/secrets/reveal`), Dida365/TickTick, then custom MCP servers — `CustomMcpPanel.tsx`: admins paste a vendor's MCP config and give it a name — required by the panel, any text (「西柚MCP」); the row shows that name and, when it differs, the ASCII key the AI's tool names use (derived from the domain), Save connects first and shows the tool list (a server that does not connect is not saved). A server that wants a browser sign-in answers `sign_in_required`, and `McpSignInBox.tsx` takes over: Authorize opens the vendor's page and the server is saved once the user allows it; from another device the panel says to do it on the computer Vibe Seller is installed on (`sign_in_local_only`). Each row has Test / Turn off / Delete, and Re-authorize in place of Test once its authorization expired; config and connection errors arrive with codes the panel says in the UI language (`customMcp.configErrors.*`, `customMcp.reasons.*`), falling back to the server's sentence; members see the list only). Masked-secret handling is app-wide: the profile modal (`ProfileModal.tsx`) shows masked env keys, sends `profile_id` with the validate probe so untouched keys probe the stored secret, and offers admin reveal; the vision panel, email-account rows and the Ziniao account form (Sidebar) carry the same admin Show/Copy. Each tab's body is a separate `components/settings/*Panel.tsx` component. The `SettingsTab` union type is exported from `SettingsView.tsx` and reused by `App.tsx`; each tab has a URL slug in `lib/route.ts` (`ai` ↔ `aiAgent`); the retired `api-tokens` slug redirects to Integrations, where the API-key card lives.

## In-app update UI

`hooks/useUpdateFlow.ts` is the single owner of the update UI for one
login session: it fetches `/api/system/update-check` once (target,
merged notes, `in_app_update`), polls `/api/system/update-status`
(2 s while `downloading`/`restarting`, 10 s otherwise), and *derives*
modal visibility — no timers setting state in effects. The modal opens
on a chip click, while an apply is in flight, or auto-opens for a
`ready` update only when the server says `popup_due` (the pip path
stays quiet and applies itself once idle; the installer path is due as
soon as it is staged — see
[subsystems.md § In-app auto-update](subsystems.md#in-app-auto-update-two-paths-pip-applies-when-idle-installer-on-a-click)),
or as the manual guide for an install that cannot update itself
(`in_app_update === false`). Nothing auto-opens while the first-run
guide is still un-seen or while downloading. `稍后` / `知道了` hide it
for this browser session (`sessionStorage`, keyed by version); a new
browser session pops it again while the server still says
`popup_due`. When the server says a download failed (`manual_due` +
`download_failure`) it pops the same manual popup with one extra
line: `自动更新失败，请手动更新。失败原因：…` (truncated to one line,
full text on hover). `稍后` dismisses that ATTEMPT (key
`download-failed:<version>:<attempts>`), so the next failed attempt
pops it again, and it stops for good once the server no longer reports
it (a download reached `ready`, or the admin updated by hand). The chip
turns red (`v{x} 自动更新失败 · 点此手动更新`) and reopens it. Once an
update lands (`last_update` `ok`), it fetches
`/api/system/release-notes?since=&until=` for the from → to range
crossed and shows `UpdateAppliedModal` (`已更新到 v{x}`) once per pair
(`localStorage`), only while no other update dialog is open; a tab
whose polled `current_version` differs from the one it first saw
reloads itself.

`components/UpdateChip.tsx` is the sidebar footer entry, visible
whenever `supported` and the state is downloading / ready /
restarting, or a failed / rolled-back apply (`last_update`) or a
failed download (`download_failure`) is reported. Windows shows
`正在下载 v{x} · {pct}%` with a byte bar
(from `downloaded_bytes`/`total_bytes`), macOS/Linux an indeterminate
bar, ready flips to the accent style, restarting stays busy. A ready
chip names what its `path` means: `pip` "updates automatically when
idle", a `pip` release with `refusal` (`auto_apply` false — rolled
back before) "failed to apply and was reverted — it will not be
retried on its own", the installer path "restart to update". Clicking
it opens `UpdateAvailableModal` regardless of dismissal.

`UpdateAvailableModal` renders per state — downloading (progress),
ready and restarting (spinner; the page polls `/api/version` every 2 s
and `location.reload()` once the version changed, tolerating the
server being down; after 10 min on Windows / 3 min on macOS/Linux it
shows the manual instructions). The ready view branches on `path`:
`pip` labels the button `立即更新` ("anyway" when `running_tasks > 0`)
and says the server applies it by itself once idle — or, when
`refusal` is set and `auto_apply` is false, that this version failed
to start and was reverted and will not be retried on its own (admin
and member wordings); the installer path labels it `重启并更新`
("anyway" when `running_tasks > 0`), shows admins on Windows the
"需要在运行 Vibe Seller 的电脑上操作。" note, and the running-tasks
warning; members get `知道了` only. A failed or rolled-back apply is
noted above whichever state the dialog lands on, and an idle server
with no new download shows the apply-failure view. An install that
cannot update itself (and a failed download) keeps the manual popup —
copy-able `vibe-seller upgrade` or the installer download link. Every
mode shows `ReleaseNotesSections`: the server's
`highlights` / `notes` (merged across versions, newest first), 亮点
collapsed after 6 and 升级须知 after 4 with `展开其余 N 条`, each item
a markdown bullet with a version tag, language picked from the UI
locale with fallback to the other, plus the GitHub changelog link.
All strings are i18n'd (`update.*` keys, en + zh).

## Routing (URL is the source of truth)

TanStack Router (`src/router.tsx`); `App` is the root component and every
leaf route renders null — what is on screen is derived from the pathname
by `src/lib/route.ts` `parseNav()`. Routes: `/` (landing), `/tasks`,
`/tasks/$taskId`, `/stores/$storeId`, `/stores/$storeId/tasks/$taskId`,
`/schedules`, `/schedules/$scheduleId`, `/stores/$storeId/schedules`,
`/stores/$storeId/schedules/$scheduleId`, `/workspace`, `/settings/$tab`
(`/settings` redirects to `/settings/stores`).

- **Landing**: `/` does not redirect synchronously. When the store list
  arrives, `App` replaces `/` with the **first store** — or with
  `/tasks` when the user has none. The jump fires only if the LIVE URL
  is still exactly `/` at that moment, so a click or deep link made
  meanwhile always wins (`src/lib/landing.ts` explains the old race the
  guard prevents). An expired session and an explicit sign-out both
  bounce to `/`, so the next login follows the same rule — logout is not
  a chosen destination.
- **Scope × sub-tab**: the store part and the Tasks/Scheduled part of
  the path are independent. Sub-tab flips stay inside the current
  scope (`/stores/$id` ↔ `/stores/$id/schedules`), sidebar clicks keep
  the sub-tab, and a flip inside one store does not reload its task
  list (`lib/route.ts` `listTarget`/`scheduleTarget` build the URLs).

## Auth expiry handling

`api.ts` exports `AUTH_EXPIRED_EVENT` (`'auth:expired'`). Every wrapper method (`get` / `post` / `put` / `patch` / `del`) captures the current monotonic auth generation. A 401 dispatches the event only when that generation is still current, then throws `Error('unauthorized')`; a delayed 401 from an older login therefore cannot expire a newly authenticated user.

`hooks/useSessionBoundary.ts` owns the listener and the single teardown used by explicit logout, auth expiry, and an actual user-id change. It clears session-sensitive tasks, conversations, drafts, forms, Ziniao selections, and workspace state, then navigates to `/` for the normal landing flow. **State resets only at those three boundaries — never for navigation, same-user updates, or opening/closing forms.** Same-user tasks, drafts, inputs, and workspace edits are preserved. Raw `fetch` calls such as the startup `/api/auth/status` probe and `handleLogin` deliberately bypass the shared redirect path because they run before login.

## Responsiveness

Two rules keep the UI from feeling (or being) stuck:

- **The composer draft is not app state.** It lives in
  `lib/draftStore.ts`, a small external store read with
  `useSyncExternalStore`: a keystroke re-renders the composer and
  nothing else (as `App.tsx` state it re-rendered the sidebar, task list
  and the whole conversation). The shell still owns the draft's
  lifecycle — cleared when a task opens or is created, read on send —
  and a failed send is stashed per task (`UnsentMessage`) so its
  composer gets the text back with the error.
- **Every request has a deadline** (`lib/requestDeadline.ts`, wired into
  `api.ts`): 30 s by default, 5 minutes where a caller passes
  `timeoutMs` (git sync, browser launch, integration install). A raw
  `fetch` has none — against a server that accepted the connection and
  never answers, a send box never clears its "sending" guard — so the
  deadline rejects with `RequestTimeoutError` and callers show an error
  instead of hanging. The timeout's message carries no URL (routes hold
  store names), for exception telemetry.

## Markdown tables

Agents write reports with wide tables — a SKU list whose last column is
a sentence of reasons per row. Every markdown surface (agent messages,
task results, plans, questions, workspace files, the workspace
assistant) renders through `components/markdown/AppMarkdown.tsx`, so
every table gets the same handling:

- **Short cells stay on one line, long cells wrap.** A cell wider than
  `LONG_CELL_WIDTH` (40 columns, a CJK character counting two) gets the
  `md-cell-wrap` class from a rehype plugin (`lib/markdownPlugins.ts`)
  and wraps at a 20em minimum; numbers, names and SKUs never break.
- **Each table scrolls sideways in its own box** (`MarkdownTable`), so
  its scrollbar sits under the table. The result card is not one
  sideways scroll box any more — that put the scrollbar under the
  report's last line, out of sight, and the table looked cut off.
- **On hover: full screen, copy, download.** Full screen opens the same
  table over the window (portal; both directions scroll, the header row
  sticks; Esc / close / backdrop closes; its events never bubble to the
  card around the table). Copy puts tab-separated text on the clipboard
  (pastes into a spreadsheet as cells). Download writes an `.xlsx` named
  after the heading above the table; plain numbers become numbers, any
  other text (`10/11`, `007`, `41%`) stays exact.

All of it works on the table already on the page: no request, and the
cells are read only on a click. The spreadsheet library (`xlsx`, about a
quarter of the app's code) is a dynamic import — loaded by the first
download or the first spreadsheet opened in the workspace, never with
the page; a static `import ... from 'xlsx'` anywhere would put it back
in the main bundle.

## First-run guide

`components/OnboardingGuide.tsx` + `hooks/useOnboardingGuide.ts` — a
three-step guide (全部店铺 / 店铺 / 常规·定时, step 3 as two labeled
blocks) that explains which tasks can enter a store's backend. It is
owned by `Sidebar` (which already has `currentUser` and stays mounted
on mobile), not `App.tsx`, and portals to `document.body` so the
drawer's CSS transform can't trap the fixed overlay. The card is
centered in every viewport while the page dims around the step's
anchor via four rects, so the highlight stays bright under the card
(re-measured every frame while the store list settles; no anchor
visible — mobile — means dim only). The card header carries a
`中文 | English` switch using the same save path as the sidebar
button; it never marks the guide seen and never advances the step.

**Seen-state is one `localStorage` key per browser**
(`vibe-seller-guide-seen`), written only when the user clicks Done /
Skip / × — a refresh before any of those shows it again, and the
auto-show needs a signed-in user (never on the login page). Replay
via the "?" button never writes or clears the key. Accepted
trade-offs: a private window, another browser or cleared site data
shows the guide again; a shared browser shows it only to the first
person. Every storage access is try/catch-guarded: if storage throws,
the guide still shows once per page load (in-memory guard, no loop).
E2E: `authenticated_page` pre-writes the key (the overlay would
otherwise cover every UI test in a fresh browser context);
`test_onboarding_guide.py` pins the whole key story across two
contexts.

## Set-up-AI prompt

While no AI is set up (`GET /api/profiles/readiness` → `{ready: false}`,
see [backend.md § AI setup check](backend.md#ai-setup-check-aiai_readinesspy)),
creating a task or opening the workspace's AI chat first asks the user
to set one up.

- **`hooks/useAiSetupGate.tsx`** (owned by `App.tsx`): `guardOpen(open)`
  wraps every New Task and New Schedule button and the Workspace page's
  AI chat switch (`guardSwitch`: the view switches at once and switches
  back, with its own dialog wording, when no AI is set up). It asks the server on
  each click and shows `components/AiSetupPrompt.tsx` instead of the
  form when not set up. When the request fails, the form opens: the
  prompt never blocks on our own error. The prompt offers *Got it*,
  the setup docs (`aiDocsUrl` in `lib/aiSetup.ts`, by UI language) in a
  new tab, or *Set up AI*, which requests the guide and navigates to
  Settings → AI.
- **`hooks/useAiSetupGuide.ts` + `components/AiSetupGuide.tsx`** (on the
  AI tab, `SettingsView`): the page dims around the Add Model button
  (`[data-tour="add-model"]`, four dim rects as in the first-run guide;
  the button stays clickable through the hole) with a short "click
  here" note. It opens when the prompt sent the user here, or on a
  first visit while not set up. Clicking the button, *Got it* or Esc
  closes it and writes `vibe-seller-ai-guide-seen` (guarded storage,
  `lib/guideStorage.ts`, shared with the first-run guide). It closes
  by itself once AI is set up, re-asking whenever the default model or
  the model list changes.
- `lib/aiSetup.ts` also holds the small store for "the prompt sent the
  user to the guide".

## Internationalization

Translations stored in `src/i18n/locales/`:
- `en/translation.json` — English
- `zh/translation.json` — Chinese

Usage: `const { t } = useTranslation(); t('key')` or `t('key', { count: 5 })`

**Initial language** (`i18n/index.ts`, pure `detectLanguage()`): a saved
choice (`localStorage['vibe-seller-language']`, per origin) wins; else
ANY entry in `navigator.languages` starting with `zh` → Chinese; else a
mainland-China OS time zone (`Asia/Shanghai` & friends, `PRC`) →
Chinese; else English. The time-zone branch exists because
`navigator.languages` reports the browser's own language list, not the
OS display language — a Chinese Windows running an English browser
still carries its OS time zone, and this product's users are mainly
China-based sellers. Anyone who prefers English switches once (sidebar
button, or the switch inside the first-run guide) and the choice is
saved.

`reportUserLanguage` (`i18n/index.ts`) sends the language to the server
(`PATCH /api/auth/me/language`) on sign-in and on every switch.

**Provider-preset strings come from the server, already translated.**
Everything about a preset comes from the catalog (`app/ai/provider_presets.py`,
synced from `main`): order, values, links, and the translations. That means a
catalog update changes what users see without a frontend release. Each preset
carries `i18n: {zh: {name, group, variant}}` and each model `i18n: {zh: {label}}`.
`components/presetI18n.ts` only picks the current language's text and falls
back to the English fields. `group` stays the stable grouping key; its display
text goes in `groupLabel`. A preset's optional `lead_languages` (base
UI-language codes) moves its button to the front of the row for those
languages — catalog order otherwise, so English can lead with OpenRouter
while Chinese leads with DeepSeek. A live-catalog preset's optional
`default_models_by_language` (base UI-language code → model id) picks the
default its Model field resolves to per language, falling back to the
preset's `ANTHROPIC_MODEL`. The frontend keeps no preset translation
table, and `presetI18n.test.ts` pins that.

## Errors link their docs section

Every failure the page shows that the user docs explain carries a
"How to fix this ↗" link (查看解决办法) to that section, in the UI's
language: `<DocsHelpLink topic="..." />`
(`components/ui/DocsHelpLink.tsx`). `lib/docsHelp.ts` is the one place
that says which failure goes where — `DOCS_HELP` holds each topic's zh
and en URL (zh at the site root, en under `/en/`), and the per-screen
maps beside it (`CLI_ERROR_HELP`, `MCP_CONFIG_ERROR_HELP`,
`taskErrorHelp`, …) turn a screen's error code into a topic. A code
missing from those maps has no docs section yet and shows no link.

- **Adding an error with a docs section:** add the topic to `DOCS_HELP`
  with both URLs written out in full, map the error to it, and render
  `DocsHelpLink` next to the error text (beside, not inside, an element
  whose exact text a test pins).
- **Integration-card help icons:** `DocsIconButton` (also exported from
  `components/ui/DocsHelpLink.tsx`) sits beside each integration card's
  title in Settings → Integrations and opens that card's own docs page in
  the UI's language. Its topics live in `DOCS_HELP`'s **Integration cards**
  group: `adsApiPage`, `apiKeysPage`, `chatBotsPage`, `workplaceCliPage`,
  `googleWorkspacePage`, `customMcpPage`, and `ticktickPage`; the
  WeCom/Feishu/DingTalk rows additionally have their own page topics. Use
  this for card navigation, not error-specific anchored links. The
  Knowledge page sidebar (`WorkspaceSidebar` in `Sidebar.tsx`) uses the
  same icon right after its 官方 / 我的技能 tabs, with the
  `knowledgePage` topic.
- **Browser-vendor links come from the spec, not `DOCS_HELP`:** each
  vendor's docs links (its `errors` / `one_account` topics) are declared
  in its `BrowserVendorSpec` and served by `/api/browser-vendors`; the
  generic vendor section renders them with `DocsHelpLink`'s `urls` mode
  (the `data-topic` label travels with the URLs). Adding a vendor means
  adding its links with the vendor, never a `docsHelp.ts` edit.
- **Vendor UI strings resolve through a fallback chain:** the vendor's
  own `<i18n_prefix><Suffix>` override, else the shared
  `browserVendor.<Suffix>` key interpolating `{{vendor}}` (the display
  name for the UI language), else the backend's own message. A vendor
  with no overrides of its own ships only its credential field labels.
  `tests/unit/test_vendor_ui_strings.py` fails the PR where any derived
  key resolves nowhere, in either locale. The chain lives ONCE in
  `lib/vendorText.ts` (with the camel-casing), and takes a *context*:
  'form' resolves the keys above (the store form's sentences may name
  the form's buttons, 「刷新」); 'task' resolves
  `<i18n_prefix>task.<Suffix>` then `browserVendor.task.<Suffix>` —
  task-view sentences may only name what that view offers (「重试」).
- **The task error banner speaks the store's vendor**
  (`components/TaskErrorNote.tsx`): when the task's store uses a
  registry vendor with a text namespace (a non-empty `i18n_prefix` —
  plain browsers and legacy backends sit in the registry without one
  and keep the generic text), the banner's sentence resolves through
  the task-context chain above, falling back to `tasks.error_<category>`
  then the raw error; and the help link goes to the vendor's
  `docs.errors` page **only when the sentence came from the vendor
  chain** — a vendor store's billing/rate-limit failure keeps the
  generic text and its `docsHelp` topic. `TasksView` resolves the
  vendor from the task's store's `browser_backend` via the shared
  `useBrowserVendors` hook (one fetch per app load, module-cached —
  the same data the store form renders from) and passes it as the
  optional `vendor` prop.
- **A failed store-browser start is one card** (`TaskErrorNote`,
  categories `needs_human_login` / `browser_start_failed` /
  `browser_busy` / `cdp_unreachable`): the shared sentence for the
  category names the store and the client (`{{store}}` from the
  optional `storeName` prop, `{{vendor}}` from the vendor's display
  name or a generic "browser client"), says what a person does, and
  quotes the client's own words (`{{detail}}`, the error without its
  `[CODE]` prefix) when it gave no finer reason. Codes that name their
  own fix (kernel, plan, local API…) keep their banner.
- **Linking an FAQ entry:** an entry inside `<details markdown="1">` has
  no heading anchor, so give the tag an `id` (the same in the zh and en
  page) and link `#that-id`; the docs site opens the entry when the
  link lands on it. A bold-paragraph FAQ entry takes `{: #id }` on the
  line under it. A heading is addressed by its own anchor
  (`pymdownx.slugs.slugify(case='lower')`, which keeps CJK).
- **The contract:** `tests/unit/test_docs_links.py` reads every
  `https://docs.vibe-sellers.com/...` link in `app/` and
  `frontend/src/` and fails when its page or anchor is not in `docs/` —
  so renaming a heading or moving an FAQ entry breaks CI, not a user's
  link. `__tests__/docsHelpLinks.test.tsx` pins which failure shows
  which topic.

## SSE Integration

`useSSE` in `hooks/useSSE.ts` connects to `/api/sse` only while the session is authenticated and enabled; anonymous/auth-loading renders do not open a stream. Logout or auth expiry closes the stream and disables late events, while same-user navigation keeps one continuous connection. It dispatches these events:

| Event | Handler |
|-------|---------|
| `task_created` | Prepend new task to list when its `store_id` matches the active view (or null + All-stores). Deduped by id so the originating tab — which already inserts the task from the POST response — doesn't double-add. |
| `task_update` | Update task status in list |
| `task_message` | Route by role: `delta` → streaming bubble, `assistant` → agent message, `tool_use` → tool call card, `thinking`/`thinking_delta` → thinking block, `result` → result card (every turn's; it replaces the agent message right before it when that is the same text — Claude Code's `result` repeats the turn's last assistant text — via `appendResult` in `lib/conversation.ts`, which the history rebuild uses too, so one answer renders once live and on reload; the card sent when the agent records its result (`provisional`) is replaced by the turn's own result, keeping the recorded text, via `addLiveResult`), `answer` → question-and-answer card. **Also reconciles status**: a task streaming output can't be `queued`/`pending`, so any of these promotes it to `running` (or `designing` when `plan_mode`) — defensive against a missed/clobbered `task_update(running)` (the `pending→queued→running` race); never disturbs terminal/active states. |
| `task_todos` | Update todo progress bar |
| `task_usage` | Patch the usage fields (list, schedule list, open task) — drives the footer's `TaskUsageMeter` (context bar + cost) |
| `task_questions` | Show question banner |
| `agent_done` | Mark agent session complete |
| `schedule_triggered` / `schedule_checked` | Refresh schedule list (`schedule_checked`: an `_ads_plans` check ran, with or without starting a task) |
| `ads_run_workspace` | Re-dispatched as `ADS_RUN_WORKSPACE_EVENT`: the open task re-reads its ads workspace cards |
| `ws_assistant_message` | Append workspace assistant message |
| `ws_assistant_turn_done` | TURN end — the assistant process lives across turns, so this is what clears `wsAssistantRunning` (composer back to Send, thinking indicator gone) and refreshes the workspace tree after the assistant's edits |
| `ws_assistant_done` | PROCESS exit (stop/crash/EOF) — clears `wsAssistantRunning` too, as the backstop so the flag has one clear rule |
| `settings_changed` | A saved app setting changed: re-dispatches `SETTINGS_CHANGED_EVENT` (`lib/settingsChanged.ts`) so views the setting gates re-read it (the web-access poll hides at once when `telemetry_enabled` turns false, without waiting for its next submit) |

### When the page loses the server

The server off, a computer asleep, or a dropped or stalled tunnel all look
the same to the page: requests get no answer. `lib/serverConnection.ts`
notices it. `api.ts` reports every request that got no answer, `useSSE`
reports the stream's drops, and a stream silent for 45 s (the server pings
at least every 30 s) gets one `/api/health` probe. While in trouble the page
probes `/api/health` every 3 s. The first answer (a probe, any request, or
the stream reopening) fires `CONNECTION_RESTORED_EVENT`, and `useSSE` then
reloads the task and schedule lists and re-asks the top banner (waiting
tasks, schedules, integrations, ads). Events sent while the page could not
hear the server are never replayed, so without this the banner stays stale
until a reload. The ads nudge is the page's own (`ADS_RECHECK_EVENT`):
the top banner re-asks its ads state, and `useAdsWorkspaceEnabled`
re-reads the workspace availability (the sidebar entry and the
card's button), both read from this server, not the ads service. That is not the
server's `ADS_AUTH_EVENT`: panels that would answer it with a call to
the ads service (the settings panel) still react only to the server's
word, since a mere outage must not set one off from every open panel.

There is no banner for the outage itself. A request that got no answer
rejects with `ServerUnreachableError` (still a `TypeError`, as fetch's own
error was). Its message is `connection.unreachable`, so the place the user
clicked shows that one sentence instead of "Failed to fetch".
`isUnreachable(e)` matches only that error, so a `TypeError` from a bug
never reads as a lost connection.

## Development

```bash
cd frontend
pnpm install
pnpm dev --port 5174    # Dev server with API proxy to :8000
pnpm build              # Production build to dist/
pnpm lint               # ESLint check
```

## Vite Config

- `@vitejs/plugin-react` for JSX/React support
- `@tailwindcss/vite` for Tailwind CSS 4 integration
- Proxy: `/api` → `http://127.0.0.1:8000` (backend)
