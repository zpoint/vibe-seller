// Where the user docs explain how to fix each failure the app shows.
//
// One entry per failure, in both languages: the docs site serves the
// Chinese page at the root and the English one under /en/, and a
// heading's anchor is its own text (so the two differ). The URLs are
// written out in full on purpose: tests/unit/test_docs_links.py finds
// every docs.vibe-sellers.com link in the app and checks that its page
// and anchor exist in docs/, so a renamed heading fails CI instead of
// sending a user to the top of a page.
//
// An FAQ entry inside <details> is addressed by the id on its <details>
// tag; the docs site opens the entry when the link lands on it.

export interface DocsHelp {
  zh: string
  en: string
}

export const DOCS_HELP = {
  /** Task scopes and where each kind is created, for the top help button. */
  taskScopes: {
    zh: 'https://docs.vibe-sellers.com/using-tasks/#任务的两种范围在哪里创建决定了它能做什么',
    en: 'https://docs.vibe-sellers.com/en/using-tasks/#two-scopes-where-you-create-a-task-decides-what-it-can-do',
  },

  /** Remote control (Settings → Remote Control): the help icon beside the
   *  card's title opens the overview page. */
  chatChannels: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/',
  },
  /** One page per chat app, for the help icon beside its row. */
  chatChannelsWecom: {
    zh: 'https://docs.vibe-sellers.com/chat-wecom/',
    en: 'https://docs.vibe-sellers.com/en/chat-wecom/',
  },
  chatChannelsFeishu: {
    zh: 'https://docs.vibe-sellers.com/chat-with-bot-feishu/',
    en: 'https://docs.vibe-sellers.com/en/chat-with-bot-feishu/',
  },
  chatChannelsDingtalk: {
    zh: 'https://docs.vibe-sellers.com/chat-dingtalk/',
    en: 'https://docs.vibe-sellers.com/en/chat-dingtalk/',
  },
  chatChannelsSlack: {
    zh: 'https://docs.vibe-sellers.com/chat-channel-slack/',
    en: 'https://docs.vibe-sellers.com/en/chat-channel-slack/',
  },
  /** A bot the chat app refused to connect, or that stopped working. */
  chatChannelsBadCredentials: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-credentials-rejected',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-credentials-rejected',
  },
  chatChannelsConnectionLimit: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-connection-limit',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-connection-limit',
  },
  chatChannelsBotNotEnabled: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-bot-not-enabled',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-bot-not-enabled',
  },
  chatChannelsReplaced: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-replaced',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-replaced',
  },
  chatChannelsSocketModeOff: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-socket-mode-off',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-socket-mode-off',
  },
  /** Saving, linking, unlinking or reconnecting failed in the panel. */
  chatChannelsActionFailed: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-action-failed',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-action-failed',
  },
  /** The bot keeps retrying: this computer cannot reach the chat app. */
  chatChannelsRetrying: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-network-unreachable',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-network-unreachable',
  },
  /** The platform refused to let the bot send (missing send permission). */
  chatChannelsSendPermissionDenied: {
    zh: 'https://docs.vibe-sellers.com/chat-channels/#chat-send-permission-denied',
    en: 'https://docs.vibe-sellers.com/en/chat-channels/#chat-send-permission-denied',
  },

  // ── Ziniao (store setup, task errors) ──
  ziniaoNoPermission: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#报错无权限通过-webdriver-登录',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#无权限通过-webdriver-登录-when-binding-a-store',
  },
  ziniaoNewTerminal: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#报错检测到您在新终端登录',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#检测到您在新终端登录-when-binding-a-store',
  },
  /** The account's login asks for two-step verification on every
   *  automated start: how the main account turns it off. */
  ziniaoTwoStepVerification: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#ziniao-two-step-verification',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#ziniao-two-step-verification',
  },
  ziniaoCredentials: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#凭据存在哪里',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#where-the-credentials-are-stored',
  },
  /** WSL: Ziniao is started on the Windows side by ziniao_webdriver.bat. */
  ziniaoWslLauncher: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#windowswsl让紫鸟进入开发者模式ziniao_webdriverbat',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat',
  },
  /** Developer mode, and how Vibe Seller restarts Ziniao into it. */
  ziniaoDeveloperMode: {
    zh: 'https://docs.vibe-sellers.com/ziniao/#开通前提开发者模式与-webdriver-登录',
    en: 'https://docs.vibe-sellers.com/en/ziniao/#prerequisites-developer-mode-and-webdriver-login',
  },
  /** Any other Ziniao failure: the page of Ziniao setup and errors. */
  ziniaoPage: {
    zh: 'https://docs.vibe-sellers.com/ziniao/',
    en: 'https://docs.vibe-sellers.com/en/ziniao/',
  },

  // Browser-vendor links (store setup) do NOT live here: each vendor's
  // spec carries its own docs links (served by /api/browser-vendors and
  // rendered with DocsHelpLink's `urls` mode), so a vendor's docs are
  // declared with the vendor. Ziniao's entries above are grandfathered
  // until its migration.

  // ── Browser kernels (task errors) ──
  /** A store on a Firefox / non-Chrome kernel: UNSUPPORTED_KERNEL. */
  browserKernel: {
    zh: 'https://docs.vibe-sellers.com/browsers/#店铺要用-chrome-内核',
    en: 'https://docs.vibe-sellers.com/en/browsers/#stores-must-use-a-chrome-kernel',
  },
  /** A store-browser start failure the operator must fix (browsers page). */
  browserLoginRequired: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-login-required',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-login-required',
  },
  browserClientNotRunning: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-client-not-running',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-client-not-running',
  },
  browserAccountMismatch: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-account-mismatch',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-account-mismatch',
  },
  browserApiNotEnabled: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-api-not-enabled',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-api-not-enabled',
  },
  browserPlanRequired: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-plan-required',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-plan-required',
  },
  browserStoreUnavailable: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-store-unavailable',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-store-unavailable',
  },
  browserStoreNotFound: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-store-not-found',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-store-not-found',
  },
  browserStartFailed: {
    zh: 'https://docs.vibe-sellers.com/browsers/#error-browser-start-failed',
    en: 'https://docs.vibe-sellers.com/en/browsers/#error-browser-start-failed',
  },

  // ── AI models (task errors) ──
  aiAuthFailed: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#auth-failed',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#auth-failed',
  },
  aiConnectionFailed: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#connection-failed',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#connection-failed',
  },
  /** Native Claude with no usable credential at all: the fix is to
   *  set up any provider (or log Claude Code in), not "check a key".
   *  zh links the DeepSeek section — the fix the zh sentence names
   *  (Chinese users don't use Claude; the login FAQ is en-only). */
  aiClaudeNotLoggedIn: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#deepseek',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#claude-not-logged-in',
  },
  aiBalanceOrQuota: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#balance-or-quota',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#balance-or-quota',
  },
  aiFaq: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#常见问题',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#faq',
  },
  /** The profile modal's live model list failed to load: how to pick
   *  a model anyway (from the list once it loads, or an id typed by
   *  hand) — the OpenRouter section, whose "picking a model" part
   *  every live-catalog preset follows. */
  modelPickerFailed: {
    zh: 'https://docs.vibe-sellers.com/llm-keys/#openrouter',
    en: 'https://docs.vibe-sellers.com/en/llm-keys/#openrouter',
  },

  // ── Email ──
  emailLoginFailed: {
    zh: 'https://docs.vibe-sellers.com/email/#test-connection-failed',
    en: 'https://docs.vibe-sellers.com/en/email/#test-connection-failed',
  },
  emailAlreadyAdded: {
    zh: 'https://docs.vibe-sellers.com/email/#already-added',
    en: 'https://docs.vibe-sellers.com/en/email/#already-added',
  },

  // ── Amazon Ads API ──
  adsServiceUnreachable: {
    zh: 'https://docs.vibe-sellers.com/ads-api/#ads-service-unreachable',
    en: 'https://docs.vibe-sellers.com/en/ads-api/#ads-service-unreachable',
  },
  /** Where the guide picks up after an authorization: step 4 and what
   *  follows it (the first ad tasks). The success dialog links here. */
  adsAfterAuthorizing: {
    zh: 'https://docs.vibe-sellers.com/ads-api/#4-回到页面点授权完成',
    en: 'https://docs.vibe-sellers.com/en/ads-api/#4-come-back-and-click-done-authorizing',
  },
  adsNotYetAuthorized: {
    zh: 'https://docs.vibe-sellers.com/ads-api/#not-yet-authorized',
    en: 'https://docs.vibe-sellers.com/en/ads-api/#not-yet-authorized',
  },
  /** Ziniao refuses to show the consent page until its domain is allowlisted. */
  adsZiniaoBlocked: {
    zh: 'https://docs.vibe-sellers.com/ads-api/#ziniao-blocked',
    en: 'https://docs.vibe-sellers.com/en/ads-api/#ziniao-blocked',
  },
  /** The ads workspace: the card's help icon beside the open button, and
   *  for now where that button leads before the workspace is available. */
  adsWorkspace: {
    zh: 'https://docs.vibe-sellers.com/ads-api/#广告工作台',
    en: 'https://docs.vibe-sellers.com/en/ads-api/#ads-workspace',
  },

  // ── WeCom / Feishu / DingTalk / Google Workspace ──
  cliDownloadFailed: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli/#download-failed',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli/#download-failed',
  },
  /** WeCom grants each permission for 7 days; renewing it. */
  wecomPermissionExpired: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-wecom/#permission-expired',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-wecom/#permission-expired',
  },
  cliDoesNotRun: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-wecom/#does-not-run',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-wecom/#does-not-run',
  },
  feishuMissingScopes: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-feishu/#admin-restricted-permissions',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-feishu/#admin-restricted-permissions',
  },
  feishuNoRefreshToken: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-feishu/#no-refresh-token',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-feishu/#no-refresh-token',
  },
  dingtalkCliAccess: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-dingtalk/#admin',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-dingtalk/#admin',
  },
  googleAccessBlocked: {
    zh: 'https://docs.vibe-sellers.com/google-workspace/#access-blocked',
    en: 'https://docs.vibe-sellers.com/en/google-workspace/#access-blocked',
  },
  googleSignInExpired: {
    zh: 'https://docs.vibe-sellers.com/google-workspace/#sign-in-expired',
    en: 'https://docs.vibe-sellers.com/en/google-workspace/#sign-in-expired',
  },
  googleWebClient: {
    zh: 'https://docs.vibe-sellers.com/google-workspace/#key-for-a-website',
    en: 'https://docs.vibe-sellers.com/en/google-workspace/#key-for-a-website',
  },
  googleSignInKey: {
    zh: 'https://docs.vibe-sellers.com/google-workspace/#2-创建你的-google-登录密钥只做一次',
    en: 'https://docs.vibe-sellers.com/en/google-workspace/#2-create-your-google-sign-in-key-once',
  },

  // ── Custom MCP servers ──
  mcpTokenInvalid: {
    zh: 'https://docs.vibe-sellers.com/mcp-custom/#token-invalid',
    en: 'https://docs.vibe-sellers.com/en/mcp-custom/#token-invalid',
  },
  mcpSampleHeader: {
    zh: 'https://docs.vibe-sellers.com/mcp-custom/#sample-header',
    en: 'https://docs.vibe-sellers.com/en/mcp-custom/#sample-header',
  },
  mcpOauth: {
    zh: 'https://docs.vibe-sellers.com/mcp-custom/#oauth-sign-in',
    en: 'https://docs.vibe-sellers.com/en/mcp-custom/#oauth-sign-in',
  },
  mcpVariable: {
    zh: 'https://docs.vibe-sellers.com/mcp-custom/#config-variable',
    en: 'https://docs.vibe-sellers.com/en/mcp-custom/#config-variable',
  },

  // ── Chat bots ──
  chatBotTestFailed: {
    zh: 'https://docs.vibe-sellers.com/chat-bots/#test-errors',
    en: 'https://docs.vibe-sellers.com/en/chat-bots/#test-errors',
  },

  /** The Knowledge page (知识库), for the help icon in its header. */
  knowledgePage: {
    zh: 'https://docs.vibe-sellers.com/knowledge/',
    en: 'https://docs.vibe-sellers.com/en/knowledge/',
  },

  // ── Integration cards (Settings → Integrations): the help icon
  //    beside each card's title opens the card's own docs page. A
  //    failure inside a card still links its anchored section above. ──
  /** Vibe Seller 广告 API 服务 (Amazon Ads). */
  adsApiPage: {
    zh: 'https://docs.vibe-sellers.com/ads-api/',
    en: 'https://docs.vibe-sellers.com/en/ads-api/',
  },
  /** API keys: connecting an external agent over MCP. */
  apiKeysPage: {
    zh: 'https://docs.vibe-sellers.com/mcp/',
    en: 'https://docs.vibe-sellers.com/en/mcp/',
  },
  /** 群机器人 (WeCom / DingTalk / Feishu / Slack webhooks). */
  chatBotsPage: {
    zh: 'https://docs.vibe-sellers.com/chat-bots/',
    en: 'https://docs.vibe-sellers.com/en/chat-bots/',
  },
  /** Workplace CLIs: the overview page of 企业微信 / 飞书 / 钉钉. */
  workplaceCliPage: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli/',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli/',
  },
  workplaceCliWecomPage: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-wecom/',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-wecom/',
  },
  workplaceCliFeishuPage: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-feishu/',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-feishu/',
  },
  workplaceCliDingtalkPage: {
    zh: 'https://docs.vibe-sellers.com/workplace-cli-dingtalk/',
    en: 'https://docs.vibe-sellers.com/en/workplace-cli-dingtalk/',
  },
  /** Google Workspace. */
  googleWorkspacePage: {
    zh: 'https://docs.vibe-sellers.com/google-workspace/',
    en: 'https://docs.vibe-sellers.com/en/google-workspace/',
  },
  /** 滴答清单 / TickTick. */
  ticktickPage: {
    zh: 'https://docs.vibe-sellers.com/ticktick/',
    en: 'https://docs.vibe-sellers.com/en/ticktick/',
  },
  /** Custom MCP servers. */
  customMcpPage: {
    zh: 'https://docs.vibe-sellers.com/mcp-custom/',
    en: 'https://docs.vibe-sellers.com/en/mcp-custom/',
  },

  // ── Sign-in ──
  loginPassword: {
    zh: 'https://docs.vibe-sellers.com/faq-login/#登录密码怎么设置和找回',
    en: 'https://docs.vibe-sellers.com/en/faq-login/#how-do-i-set-up-or-recover-the-login-password',
  },
} as const satisfies Record<string, DocsHelp>

export type DocsHelpTopic = keyof typeof DOCS_HELP

/** The docs link for *topic*, in the UI's language (English unless the
 *  UI is Chinese — the same rule as the AI setup guide's link). */
export function docsHelpUrl(topic: DocsHelpTopic, language: string | undefined): string {
  const entry: DocsHelp = DOCS_HELP[topic]
  return (language || 'en').startsWith('zh') ? entry.zh : entry.en
}

// Which failure is which topic, per screen. A failure missing here has
// no section in the docs yet.

/** Remote Control: a bot the panel says is stopped, by its error code
 *  (app/chat_channels/manager.py + the platform adapters). */
export const CHAT_CHANNEL_ERROR_HELP: Partial<Record<string, DocsHelpTopic>> = {
  bad_credentials: 'chatChannelsBadCredentials',
  connection_limit: 'chatChannelsConnectionLimit',
  bot_not_enabled: 'chatChannelsBotNotEnabled',
  replaced: 'chatChannelsReplaced',
  socket_mode_off: 'chatChannelsSocketModeOff',
  send_permission_denied: 'chatChannelsSendPermissionDenied',
}

/** Workplace CLI / Google Workspace errors (``integrations.cli.error.<code>``). */
export const CLI_ERROR_HELP: Partial<Record<string, DocsHelpTopic>> = {
  download_failed: 'cliDownloadFailed',
  does_not_run: 'cliDoesNotRun',
  google_client_web: 'googleWebClient',
  google_client_invalid: 'googleSignInKey',
}

/** Workplace CLI notices our docs explain (``integrations.cli.notice.<key>``);
 *  feishu_missing_scopes links its docs entry as the notice's own guide. */
export const CLI_NOTICE_HELP: Partial<Record<string, DocsHelpTopic>> = {
  feishu_no_refresh_token: 'feishuNoRefreshToken',
  dingtalk_cli_access: 'dingtalkCliAccess',
}

/** Custom MCP: a save refused with a ``config_*`` code (app/custom_mcp.py). */
export const MCP_CONFIG_ERROR_HELP: Partial<Record<string, DocsHelpTopic>> = {
  config_placeholder: 'mcpSampleHeader',
  config_masked: 'mcpSampleHeader',
  config_variable: 'mcpVariable',
  config_oauth: 'mcpOauth',
}

/** Custom MCP: a connection that failed for *reason* (app/custom_mcp_probe.py). */
export const MCP_REASON_HELP: Partial<Record<string, DocsHelpTopic>> = {
  unauthorized: 'mcpTokenInvalid',
}

/** A failed task's error categories (app/errors.py) that the docs explain. */
const TASK_ERROR_HELP: Partial<Record<string, DocsHelpTopic>> = {
  auth_failed: 'aiAuthFailed',
  connection_failed: 'aiConnectionFailed',
  claude_not_logged_in: 'aiClaudeNotLoggedIn',
  billing_error: 'aiBalanceOrQuota',
  rate_limit: 'aiBalanceOrQuota',
  invalid_request: 'aiFaq',
  // A failed browser start (app/browser/start_failure.py) records the
  // inject taxonomy code, snake-cased, as the category. Every one maps
  // to its browsers-page entry.
  unsupported_kernel: 'browserKernel',
  login_required: 'browserLoginRequired',
  client_not_running: 'browserClientNotRunning',
  account_mismatch: 'browserAccountMismatch',
  api_not_enabled: 'browserApiNotEnabled',
  plan_required: 'browserPlanRequired',
  store_unavailable: 'browserStoreUnavailable',
  store_not_found: 'browserStoreNotFound',
  // A login check automation cannot pass: the main account turns it
  // off for this account (only Ziniao raises it today).
  needs_human_login: 'ziniaoTwoStepVerification',
  browser_start_failed: 'browserStartFailed',
}

/** The docs section for a failed task's error, or null when the docs
 *  have nothing on it. A Ziniao that WSL could not reach is said in the
 *  error text itself (it links the launcher download). */
export function taskErrorHelp(category: string | null | undefined, error: string): DocsHelpTopic | null {
  const topic = category ? TASK_ERROR_HELP[category] : undefined
  if (topic) return topic
  if (error.includes('/api/ziniao/launcher')) return 'ziniaoWslLauncher'
  // A store on a Firefox / other non-Chrome kernel: keyed on the
  // STABLE taxonomy code the error surfaces (UnsupportedKernel prefixes
  // it to its text), never on translatable prose.
  if (error.includes('UNSUPPORTED_KERNEL')) return 'browserKernel'
  return null
}
