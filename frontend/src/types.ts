import type { TurnFile } from './lib/turnFiles'

// ─── Types ───────────────────────────────────────────
export type ServerPlatform = 'mac' | 'windows' | 'wsl' | 'linux'
interface ReleaseNote {
  version: string; name: string; body: string; url: string; published_at: string | null;
}
export interface UpdateCheckResult {
  dev: boolean
  update_available?: boolean
  current_version?: string
  latest_version?: string
  channel?: 'stable' | 'nightly'
  platform?: ServerPlatform
  upgrade_command?: string | null
  download_url?: string | null
  releases_page_url?: string
  releases?: ReleaseNote[]
  /** True when this install updates in-app (background download +
   *  "重启并更新"); false → the popup shows the manual upgrade path. */
  in_app_update?: boolean
  /** Release notes of all pending versions merged by section, newest
   *  version first (app/release_notes.py). */
  highlights?: ReleaseHighlight[]
  notes?: ReleaseNoteItem[]
}
export interface ReleaseHighlight { version: string; zh: string; en: string }
export interface ReleaseNoteItem { version: string; text: string }
/** GET /api/system/release-notes?since=&until= — the merged notes for a
 *  range this server already crossed. /update-check cannot describe it:
 *  it only ever lists releases NEWER than the running version. */
export interface ReleaseNotesRange {
  since: string
  until: string
  /** Version tags, newest first — not the release objects. */
  releases: string[]
  highlights: ReleaseHighlight[]
  notes: ReleaseNoteItem[]
}
type AutoUpdateState = 'idle' | 'downloading' | 'ready' | 'error' | 'restarting'
/** Which of the two apply paths a release is on. `pip` changes only the
 *  Python package (a few MB, applied by the server itself when idle);
 *  `installer` changes the bundled runtime, so nothing happens until an
 *  admin clicks. null = nothing is staged. */
type UpdatePath = 'pip' | 'installer'
type LastUpdateOutcome = 'ok' | 'rolled_back' | 'failed'
/** How the last apply was started: by the idle watcher, or by a click
 *  (the latter after the ready-but-never-idle day was up). */
type LastUpdateTrigger = 'auto_idle' | 'manual' | 'manual_after_24h'
/** What the PREVIOUS apply did, kept by the server across restarts
 *  (`<VIBE_HOME>/updates/last.json`). Without it a rolled-back update
 *  would look like one that never happened. */
export interface LastUpdate {
  status: LastUpdateOutcome
  from: string
  to: string
  /** ISO8601 UTC. */
  at: string
  path: UpdatePath
  trigger: LastUpdateTrigger
  stage: string | null
  error: string | null
  error_class: string | null
  seconds: number | null
}
/** A release the server found and could not download, kept across
 *  restarts (`<VIBE_HOME>/updates/download-failed.json`). Reported only
 *  while it is still newer than the running version: updating by hand
 *  ends it. */
export interface DownloadFailure {
  version: string
  path: UpdatePath
  stage: string
  error: string
  /** Failures of THIS version so far; a newer release starts at 1. */
  attempts: number
  /** Epoch seconds of the latest failure. */
  at: number
}
/** How to update by hand: a download link (Windows) or a command
 *  (macOS/Linux). The same route `/update-check` hands out. */
export interface ManualRoute {
  upgrade_command: string | null
  download_url: string | null
}
export interface UpdateStatus {
  supported: boolean
  state: AutoUpdateState
  version: string | null
  current_version: string
  downloaded_bytes: number | null
  total_bytes: number | null
  error: string | null
  running_tasks: number
  platform: ServerPlatform
  path: UpdatePath | null
  /** True exactly when the server will apply this on its own: the pip
   *  path, AND not a release it already applied and had to put back.
   *  A rolled-back release is never auto-applied a second time — an
   *  admin's click is the only thing that runs it again. */
  auto_apply: boolean
  /** The release an apply already rolled back (or failed to install),
   *  when that is the one on offer. Null for every other version: a
   *  newer release clears it and auto-apply comes back by itself. */
  refusal: { version: string; status: string; stage: string | null } | null
  /** The server's answer to "should we ask the admin?" — installer: as
   *  soon as it is ready; pip: only after a day of never being idle.
   *  The frontend reads this flag and keeps no timer of its own. */
  popup_due: boolean
  /** Epoch seconds when this version reached `ready`, or null. */
  ready_since: number | null
  last_update: LastUpdate | null
  download_failure: DownloadFailure | null
  /** The server's answer to "send the admin the manual route now": a
   *  download failed and no newer attempt is under way. Like
   *  `popup_due`, the frontend keeps no rule of its own for it. */
  manual_due: boolean
  manual_update: ManualRoute
}
export interface Store {
  id: string; name: string; browser_backend: string; browser_config: Record<string, unknown>;
  ziniao_account_id: string | null; browser_oauth: string | null;
  platforms: string[]; countries: string[];
  platform_countries: Record<string, string[]>;
  created_at: string; updated_at: string;
}
export interface Task extends TaskUsage {
  id: string; store_id: string | null; parent_task_id?: string | null; title: string; description: string | null;
  status: string; plan: string | null; plan_history: string | null; result: string | null; todos: string | null;
  // Last submission, kept even when a stop gate refused it, plus that
  // refusal as a JSON string[] of unmet gaps. See app/task_outcome.py.
  submitted_result?: string | null; review_gaps?: string | null; submission_count?: number;
  wait_condition: string | null;
  error: string | null; error_category: string | null;
  plan_mode: boolean; is_plan_only?: boolean; ai_profile_id: string | null;
  schedule_id: string | null;
  batch_id: string | null;
  created_by_name: string | null;
  // `updated_at` is on every task the API returns (TaskResponse); it was
  // simply never declared here, so code sorting by last activity could
  // not be type-checked.
  created_at: string; updated_at: string; started_at: string | null; completed_at: string | null; plan_approved_at?: string | null;
}
/** Live usage meter (app/task_usage.py) — on the task row and pushed
 *  during a run as the `task_usage` SSE event, with these names. */
export interface TaskUsage {
  cost_usd?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  cache_read_tokens?: number | null
  cache_write_tokens?: number | null
  context_tokens?: number | null
  context_window?: number | null
  usage_model?: string | null
  /** catalog = priced from the provider's rates · included = plan /
   *  free model · unpriced = model not in the catalog. */
  cost_basis?: 'catalog' | 'included' | 'unpriced' | null
  num_turns?: number | null
}
export const TASK_USAGE_FIELDS = [
  'cost_usd', 'input_tokens', 'output_tokens', 'cache_read_tokens',
  'cache_write_tokens', 'context_tokens', 'context_window', 'usage_model',
  'cost_basis', 'num_turns',
] as const satisfies readonly (keyof TaskUsage)[]
export interface PendingFile {
  id: string;
  file: File;
  preview: string;
  name: string;
}
/** A chat attachment uploaded to staging (outside the agent's cwd) and
 *  waiting for Send. Carries a preview URL, never an absolute path. */
export interface StagedAttachment {
  id: string;
  filename: string;
  contentType: string;
  url: string;
}
export interface WsFile {
  path: string;
  name: string;
  size: number;
  has_content?: boolean;
}
/** One run-data folder in the lazy listing: the folder's path
 *  (relative to the store's data root) and its direct file count.
 *  The files themselves load on expand. */
export interface WsDataFolder {
  folder: string;
  file_count: number;
}
export interface WsStoreProfile {
  slug: string;
  path: string;
  files: WsFile[];
  file_count: number;
  has_content: boolean;
  data_path: string;
  data_folders: WsDataFolder[];
  data_root_file_count: number;
  data_file_count: number;
}
export interface WsSkill {
  slug: string;
  path: string;
  files: WsFile[];
  file_count: number;
  description: string;
  source: 'builtin' | 'imported' | 'custom';
  origin_url?: string;
}
/** A directory the listing could not read (locked, permissions).
 *  Named so the UI can say so; everything else still loads. */
export interface WsReadError {
  section: string;
  path: string;
}
export interface WsStructured {
  skills: WsSkill[];
  store_profiles: WsStoreProfile[];
  project_knowledge: WsFile[];
  local_knowledge: WsFile[];
  root_files: WsFile[];
  errors?: WsReadError[];
}
export interface AgentMessage {
  role: string;
  content: string;
}
export interface TodoItem {
  content: string;
  status: 'pending' | 'in_progress' | 'completed';
  activeForm: string;
}
export interface ZiniaoAccount {
  id: string; name: string; company: string; username: string;
  socket_port: number; client_path: string | null; created_at: string;
}
export interface ZiniaoBrowserProfile {
  browser_name: string;
  browser_oauth: string;
}
/** One store/profile a browser vendor's client lists (generic StoreRef). */
export interface VendorStoreRef {
  name: string;
  platform: string;
  remote_env: string;
  /** The stable id to bind and reopen by ('' → the name IS the ref). */
  ref?: string;
  /** False when the env exists but cannot be opened (greyed out). */
  available?: boolean;
  /** Why an unavailable env cannot be opened — a stable token from
   *  the contract's UNAVAILABLE_TOKENS, translated via
   *  browserVendor.unavailable.<token>. */
  unavailable_reason?: string;
  /** The vendor's own words about it (tooltip / fallback text). */
  unavailable_detail?: string;
}
/** One credential field of a browser vendor's machine login (spec-driven). */
interface VendorCredentialField {
  key: string;
  label_i18n: string;
  secret: boolean;
  required: boolean;
}
/** A docs help link a vendor's UI shows (zh/en URLs + the link's label). */
export interface VendorDocsLink {
  topic: string;
  zh: string;
  en: string;
}
/**
 * A browser vendor's metadata, from GET /api/browser-vendors (the backend
 * BrowserVendorSpec). The store form renders backend options, credential
 * fields and the profile picker from this — no per-vendor branches.
 */
export interface BrowserVendor {
  key: string;
  display_name_en: string;
  display_name_zh: string;
  kind: 'antidetect' | 'plain';
  platforms: string[];
  selectable: boolean;
  /**
   * The account rule (R8): 'single' = one account per machine (every
   * anti-detect vendor whose API cannot serve several at once),
   * 'multi' = the API takes the account on every call; 'none' is for
   * plain browsers only. Separate from whether credential_fields are
   * stored (empty = the user signs in in the client).
   */
  account_cardinality: 'none' | 'single' | 'multi';
  credential_fields: VendorCredentialField[];
  lists_profiles: boolean;
  profiles_scope: 'login' | 'account';
  picker_kind: 'none' | 'generic' | 'custom';
  i18n_prefix: string;
  docs: Record<string, VendorDocsLink>;
}
export interface Profile {
  id: string
  name: string
  description: string
  env: Record<string, string>
  load_global_mcp?: boolean
  // A non-Claude profile with no context window the upgrade could fill
  // (an unknown model): long tasks can outgrow it. From GET /api/profiles.
  context_window_missing?: boolean
}
export interface AuthUser {
  id: string; username: string; email: string | null; role: string; is_active: boolean;
  avatar_url: string | null; plan_mode_default: boolean; debug_mode: boolean; default_profile_id: string; sync_profile_to_schedules: boolean; created_at: string;
}

// One selectable image model, as served by GET /api/vision/config and
// the image_request SSE event. Price is a per-image hint in both USD
// and (fixed-rate) CNY; the UI shows one based on the active language.
export interface ImageModelOption {
  id: string
  provider: string
  label: string
  usd: number
  cny: number
  default?: boolean
}

// ─── Conversation stream types ───────────────────────
export type ConversationItemType =
  | 'plan' | 'user_message' | 'agent_message'
  | 'streaming' | 'question' | 'execution_separator'
  | 'result' | 'tool_call' | 'thinking' | 'answer'
  | 'image_request' | 'generated_image' | 'notice' | 'schedule_draft'

export interface PlanVersion {
  version: number
  content: string
  isCurrent: boolean
}

/** A backend-authored transcript notice (role `notice`, JSON body). */
export interface TaskNotice {
  kind: string
  model?: string | null
  files?: string[]
  /** private_path_output: whose private path a step's output showed */
  source?: 'vendor' | 'profile_db'
  vendor_name_en?: string
  vendor_name_zh?: string
  /** ads_auth: the store whose Amazon Ads authorization needs renewing */
  store_id?: string
  /** ads_auth: a person removed that authorization in Settings while the
   *  task ran — its ads now go through the browser */
  removed?: boolean
  /** ad_apply: execution started against the frozen approval; the
   *  changes it will be held to (empty when the approval froze none) */
  confirmed?: boolean
  changes?: string[]
}

export interface ConversationItem {
  id: string
  type: ConversationItemType
  timestamp: string
  plan?: PlanVersion
  message?: { role: string; content: string }
  questions?: { request_id: string; questions: { header?: string; question: string; options?: { label: string; description?: string }[] }[] }
  // The user sent a chat follow-up instead of answering this question —
  // the card is retired as "you replied instead", not "answered".
  questionInterrupted?: boolean
  result?: string
  // A result card shown before the turn's own result arrives (the agent
  // recorded its result); that result takes its place.
  provisionalResult?: boolean
  toolCall?: { tool: string; input?: Record<string, unknown> }
  thinking?: { content: string; isStreaming: boolean }
  notice?: TaskNotice
  imageRequest?: {
    requestId: string
    prompt: string
    model: string
    models: ImageModelOption[]
    referenceImages: string[]
    outputName?: string
    kind?: string
    resolved?: boolean
    expired?: boolean
    // The user sent a chat message instead of confirming — the card is
    // retired (non-actionable) and the image was NOT generated.
    interrupted?: boolean
    // Confirmed and the image is actively generating (kie.ai poll,
    // ~1-2 min). Drives the "generating…" state in ImageRequestCard.
    generating?: boolean
  }
  // On a result: the files that turn handed to the user
  // (lib/turnFiles.ts), shown in its card.
  turnFiles?: TurnFile[]
  scheduleDraft?: ScheduleDraft
  generatedImage?: {
    requestId: string
    path: string
    url: string
    prompt?: string
    model?: string
    kind?: string
  }
}

export type AppView = 'tasks' | 'workspace' | 'settings'

export type SchedulePhaseMode = 'fanout' | 'single' | 'two_phase'

export type SchedulePlanStatus =
  | 'none' | 'planning' | 'pending_approval' | 'ready' | 'failed'

/** A schedule the agent drafted from a conversation (a task's
 *  `schedule_draft` message, app/routers/schedule_drafts.py). The user
 *  saves it through the create-schedule form. `status` is what the card
 *  shows: open, saved (`schedule_id` set), dismissed (form closed; it
 *  can be reopened) or superseded (a newer draft replaced it). Timing is
 *  null where the user did not say. */
/** A file attached to a schedule (or staged for one: a form's new file,
 *  a draft's file). Each run of the schedule finds it among its uploaded
 *  files. */
export interface ScheduleAttachment {
  id: string
  file_name: string
  file_type: string
  file_size: number
}

export type ScheduleDraftStatus = 'open' | 'saved' | 'dismissed' | 'superseded'

export interface ScheduleDraft {
  draft_id: string
  title: string
  prompt: string
  /** Files the agent attached: staged, attached to the schedule only
   *  if they are still on the form when the user saves it. */
  files?: ScheduleAttachment[]
  store_id: string | null
  store_name: string | null
  /** From a store task: saved for that store only. */
  store_locked: boolean
  per_store: boolean
  schedule_type: Schedule['schedule_type'] | null
  interval_value: number | null
  schedule_time: string | null
  schedule_day: number | null
  timezone: string | null
  status: ScheduleDraftStatus
  schedule_id: string | null
}

export interface Schedule {
  id: string
  store_id: string | null
  title: string
  description: string | null
  platform: string | null
  country: string | null
  plan: string | null
  /** Files every run gets in its uploads, as a task's attachments. */
  attachments?: ScheduleAttachment[]
  /** The task this schedule was saved from (a chat draft); the title
   *  is null once that task is deleted. */
  source_task_id?: string | null
  source_task_title?: string | null
  schedule_type: 'minutes' | 'hours' | 'days' | 'weekly' | 'monthly'
  schedule_time: string
  schedule_day: number | null
  interval_value: number
  timezone: string
  is_active: boolean
  phase_mode: SchedulePhaseMode
  // true = "review the plan before it runs": the AI writes a plan and
  // nothing runs until a person approves it. false (default) = auto.
  plan_mode: boolean
  // Parent finalize/reduce step registered by the plan agent for an
  // all-stores fanout schedule (null = none). See finalize_reaper.
  finalize_description: string | null
  // Fanout children run one store at a time (Schedule.fanout_serial).
  fanout_serial?: boolean
  ai_profile_id: string | null
  created_by: string
  created_at: string
  updated_at: string
  next_run: string | null
  child_task_count: number
  last_run_status: string | null
  is_system?: boolean
  /** When a fire last ran its check (the ads plans schedule). */
  last_checked_at?: string | null
  plan_status: SchedulePlanStatus
  plan_version: number
  plan_error: string | null
  current_planning_task_id: string | null
  pending_questions_count: number
  // A plan the AI wrote that waits for approval (plan_status
  // 'pending_approval'); `plan` stays the last APPROVED plan.
  proposed_plan?: string | null
  // The user's last "request changes" text, handed to the next plan.
  plan_feedback?: string | null
  // Why the plan failed, as a code (see SchedulePlanPanel).
  plan_error_code?: string | null
}

/** One schedule whose plan waits for approval (GET /api/schedules/attention). */
export interface PlanApprovalItem {
  schedule_id: string
  title: string
  store_id: string | null
  plan_version: number
  proposed_at: string
}

/** A review schedule whose AI stopped to ask the user something while
 * writing the plan (GET /api/schedules/attention). */
export interface PlannerQuestionItem {
  schedule_id: string
  title: string
  store_id: string | null
  task_id: string
}

/** A task that moves on only when a person acts (GET /api/tasks/attention):
 * a question to answer, any other wait only a reply ends, or a plan-mode
 * task's plan to review. */
export interface WaitingTaskItem {
  task_id: string
  title: string
  store_id: string | null
  kind: 'question' | 'reply' | 'plan'
  since: string | null
  deadline: string | null
}

// ─── API tokens (external-agent access) ───────────────
// A personal access token: an external agent (Claude Code, Codex,
// WorkBuddy, …) presents it as `Authorization: Bearer vst_…` and acts
// as the user who minted it. The plaintext token is returned exactly
// once, at creation — the list only ever shows the display prefix.
export interface ApiToken {
  id: string
  name: string
  prefix: string
  created_at: string
  /** null until the token has been used at least once. */
  last_used_at: string | null
  /** null = never expires. */
  expires_at: string | null
}

export interface CreatedApiToken extends ApiToken {
  /** Plaintext token — shown once, never stored server-side. */
  token: string
}

export interface EmailAccount {
  id: string
  email: string
  imap_host: string
  imap_port: number
  use_ssl: boolean
  smtp_host: string | null
  smtp_port: number | null
  smtp_use_tls: boolean
  /** Agents may send from this mailbox. Off by default. */
  allow_send: boolean
  created_at: string
  updated_at: string
}

export interface StoreEmailLink {
  id: string
  store_id: string
  email_account_id: string
  email: string
}
