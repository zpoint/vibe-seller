import posthog from 'posthog-js'
// Surveys are configured in PostHog and shown on the `survey_eligible`
// event; external loading is off, so the survey code is bundled.
import 'posthog-js/dist/surveys'

const POSTHOG_PROJECT_KEY = 'phc_NP0EO5Koq1dWqXEHwR14Po7bVqqtAdWINXiWypKU6H7'
const POSTHOG_HOST = 'https://t.vibe-sellers.com'
const INSTALL_ID_LS_KEY = 'vibe_seller.install_id'

let _initialized = false
let _enabled = false
let _installId: string | null = null

// ─── Path normalization ─────────────────────────────────────────

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function normalizePath(pathname: string): string {
  return pathname
    .split('/')
    .map((seg) => (UUID_RE.test(seg) ? '[id]' : seg))
    .join('/')
}

// API paths are reported as a fixed route shape: a segment survives
// only if it is one of the API's own static words; every other segment
// (an id, a profile or provider name, a skill slug, a file name) becomes
// [id]. Masking only UUIDs leaked e.g. `/api/profiles/<provider-name>`.
const API_STATIC_SEGMENTS = new Set([
  'ads', 'agent', 'answer', 'api', 'assistant', 'attachments', 'auth',
  'auth-url', 'authorize', 'browser', 'browsers', 'chat-bots', 'config',
  'configure', 'confirm', 'debug-mode', 'dida365', 'disable', 'disconnect',
  'discover', 'email-accounts', 'emails', 'enable',
  'execute-plan', 'file', 'files', 'files-zip', 'google-workspace',
  'history', 'image', 'info', 'knowledge', 'launcher', 'links', 'locale',
  'login', 'logout', 'mcp', 'me', 'message', 'messages', 'password',
  'pause', 'pending', 'plan', 'platforms', 'presets', 'profile', 'profiles',
  'projects', 'questions', 'raw', 'ref-proxy', 'refresh', 'release-notes', 'replan',
  'reports', 'reset', 'restart', 'resume', 'retry', 'reveal',
  'review-plan', 'run', 'schedules', 'screenshots', 'secrets',
  'send-permission', 'set-default', 'settings', 'setup-mcp', 'skill',
  'skills', 'sse', 'staged', 'start', 'status', 'steps', 'stop', 'stores',
  'structured', 'sync', 'system', 'tasks', 'telemetry', 'test', 'tokens',
  'trigger', 'unbind', 'update', 'update-check', 'update-status',
  'upload-reference', 'users',
  'validate', 'version', 'vision', 'web', 'web-access-poll', 'workspace', 'ziniao',
  'ziniao-accounts',
])

export function apiRouteShape(pathname: string): string {
  return pathname
    .split('/')
    .map((seg) => (seg === '' || API_STATIC_SEGMENTS.has(seg) ? seg : '[id]'))
    .join('/')
}

// ─── Autocapture enrichment (ported from feature-plugin) ────────
// Walks $elements_chain to find a meaningful interactive element and
// promote its label so PostHog UI shows readable text instead of
// "clicked button" / "clicked svg".

const INTERACTIVE_TAGS = new Set([
  'a', 'button', 'input', 'select', 'textarea', 'label',
])

const INTERACTIVE_CLASS_PATTERN =
  /\b(clickable|btn|button|toggle|pill|tab|switch|chip)\b/i

interface ParsedElement {
  tag_name: string
  text: string
  attrs: Record<string, string>
}

function parseChainComponent(component: string): ParsedElement | null {
  if (!component) return null
  const tagMatch = component.match(/^([a-z][a-z0-9]*)/i)
  const tag_name = tagMatch ? tagMatch[1] : ''
  const attrs: Record<string, string> = {}
  const attrRe = /attr__([a-z_-]+)="([^"]*)"/gi
  let m: RegExpExecArray | null
  while ((m = attrRe.exec(component)) !== null) {
    attrs['attr__' + m[1]] = m[2]
  }
  const textMatch = component.match(/(?:^|[;:"])text="([^"]*)"/)
  const text = textMatch ? textMatch[1] : ''
  return { tag_name, text, attrs }
}

function hasInteractivitySignal(el: ParsedElement): boolean {
  if (
    el.attrs.attr__title ||
    el.attrs.attr__aria_label ||
    el.attrs['attr__aria-label'] ||
    el.attrs.attr__role
  ) {
    return true
  }
  const cls = el.attrs.attr__class || ''
  return INTERACTIVE_CLASS_PATTERN.test(cls)
}

function extractInteractiveClassName(el: ParsedElement): string {
  const cls = el.attrs.attr__class || ''
  const match = cls.match(
    /\b(?:clickable|btn|button|toggle|pill|tab|switch|chip)[-_]?([\w-]*)/i,
  )
  if (match) {
    return match[0].replace(/[-_]/g, ' ').trim()
  }
  return ''
}

function extractIconLabel(el: ParsedElement): string {
  const cls = el.attrs.attr__class || ''
  const lucide = cls.match(/\blucide-([a-z][-a-z0-9]*)/i)
  if (lucide) return lucide[1].replace(/-/g, ' ')
  const icon = cls.match(/\b(?:icon|fa)-([a-z][-a-z0-9]*)/i)
  if (icon) return icon[1].replace(/-/g, ' ')
  return ''
}

function isRealControl(el: ParsedElement): boolean {
  const role = (el.attrs.attr__role || '').toLowerCase()
  return INTERACTIVE_TAGS.has(el.tag_name) || CONTROL_ROLES.has(role)
}

function extractLabel(el: ParsedElement, allowText: boolean): string {
  return (
    (allowText ? el.text : '') ||
    el.attrs.attr__title ||
    el.attrs.attr__aria_label ||
    el.attrs['attr__aria-label'] ||
    el.attrs.attr__placeholder ||
    el.attrs.attr__name ||
    el.attrs.attr__id ||
    extractInteractiveClassName(el) ||
    ''
  )
}

function extractLabelFromChildren(
  components: ParsedElement[],
  interactiveIdx: number,
): string {
  for (let i = 0; i < interactiveIdx; i++) {
    const child = components[i]
    const label = extractLabel(child, isRealControl(child))
    if (label) return label
    const iconLabel = extractIconLabel(child)
    if (iconLabel) return iconLabel
  }
  return ''
}

const CONTROL_ROLES = new Set(['button', 'link', 'tab', 'menuitem', 'option'])
const MAX_LABEL_CHARS = 40
const SENSITIVE_MARK = 'ph-sensitive'

/** Strip rendered text from events whose element chain touches a
 *  user-content element (class `ph-sensitive`). before_send runs it
 *  on every event so titles, descriptions, chat, plans, results,
 *  store names and file names are never recorded; the click itself
 *  is kept. */
interface SanitizableEvent {
  properties?: Record<string, unknown> | null
}

export function sanitizeSensitiveText<T extends SanitizableEvent | null>(
  event: T,
): T {
  try {
    const props = event?.properties
    if (!props) return event
    const chain = props.$elements_chain
    if (typeof chain === 'string' && chain.includes(SENSITIVE_MARK)) {
      props.$elements_chain = chain
        .split(';')
        .map((entry: string) =>
          entry.replace(/text="[^"]*"/g, 'text=""'),
        )
        .join(';')
      if (typeof props.$el_text === 'string') props.$el_text = ''
      if (typeof props.action_label === 'string') props.action_label = ''
    }
    return event
  } catch {
    return event
  }
}

function enrichAutocaptureEvent(
  event: Record<string, unknown>,
): Record<string, unknown> {
  if (!event || event.event !== '$autocapture') return event
  const props = event.properties as Record<string, unknown> | undefined
  const chain = props?.$elements_chain
  if (typeof chain !== 'string' || chain.length === 0) return event

  const components = chain
    .split(';')
    .map(parseChainComponent)
    .filter(Boolean) as ParsedElement[]
  if (components.length === 0) return event

  // Pass 1: standard interactive tag (button, a, input, ...). Free
  // text is promoted only from real controls and only when short —
  // long text is content, not a label.
  for (let i = 0; i < components.length; i++) {
    const el = components[i]
    if (INTERACTIVE_TAGS.has(el.tag_name)) {
      props!.action_element = el.tag_name
      const label =
        extractLabel(el, true) ||
        (props!.$el_text as string) ||
        extractLabelFromChildren(components, i) ||
        ''
      props!.action_label =
        label.length <= MAX_LABEL_CHARS ? label : ''
      if (
        props!.action_label &&
        props!.action_label !== props!.$el_text
      ) {
        props!.$el_text = props!.action_label
      }
      return event
    }
  }

  // Pass 2: element with interactivity signal (class / aria / role / title).
  for (let i = 0; i < components.length; i++) {
    const el = components[i]
    if (hasInteractivitySignal(el)) {
      props!.action_element = el.tag_name
      const label =
        extractLabel(el, isRealControl(el)) ||
        (props!.$el_text as string) ||
        extractLabelFromChildren(components, i) ||
        ''
      props!.action_label =
        label.length <= MAX_LABEL_CHARS ? label : ''
      if (
        props!.action_label &&
        props!.action_label !== props!.$el_text
      ) {
        props!.$el_text = props!.action_label
      }
      return event
    }
  }

  // Pass 3: fall back to the click target itself — attributes only,
  // never free text.
  const target = components[0]
  props!.action_element = target.tag_name
  const fallback =
    extractLabel(target, isRealControl(target)) ||
    (props!.$el_text as string) ||
    ''
  props!.action_label = fallback.length <= MAX_LABEL_CHARS ? fallback : ''
  if (props!.action_label && props!.action_label !== props!.$el_text) {
    props!.$el_text = props!.action_label
  }
  return event
}

// ─── Init / opt-out ─────────────────────────────────────────────

function ensureInstallId(serverInstallId: string | null): string {
  if (serverInstallId) {
    try {
      localStorage.setItem(INSTALL_ID_LS_KEY, serverInstallId)
    } catch {
      // ignore
    }
    return serverInstallId
  }
  try {
    const cached = localStorage.getItem(INSTALL_ID_LS_KEY)
    if (cached) return cached
  } catch {
    // ignore
  }
  const fallback =
    typeof crypto !== 'undefined' && crypto.randomUUID
      ? crypto.randomUUID()
      : `anon-${Date.now()}-${Math.random().toString(36).slice(2)}`
  try {
    localStorage.setItem(INSTALL_ID_LS_KEY, fallback)
  } catch {
    // ignore
  }
  return fallback
}

export function initTelemetry(
  serverInstallId: string | null,
  superProps: Record<string, string> = {},
): void {
  if (_initialized) return
  _initialized = true
  if (typeof window === 'undefined') return
  try {
    const distinctId = ensureInstallId(serverInstallId)
    _installId = distinctId
    posthog.init(POSTHOG_PROJECT_KEY, {
      api_host: POSTHOG_HOST,
      autocapture: true,
      // 'history_change' (not bare `true`) captures a $pageview on
      // client-side History API navigations, not just the first load —
      // required now that the app uses a real path-based router. Without
      // it, only the initial URL would ever be reported.
      capture_pageview: 'history_change',
      capture_pageleave: true,
      capture_exceptions: true,

      persistence: 'localStorage',
      disable_session_recording: true,
      disable_external_dependency_loading: true,
      bootstrap: { distinctID: distinctId },
      before_send: (event) => {
        try {
          const props = event?.properties as
            | Record<string, unknown>
            | undefined
          if (props && typeof props.$current_url === 'string') {
            const url = new URL(props.$current_url)
            url.pathname = normalizePath(url.pathname)
            props.$current_url = url.toString()
          }
          if (props && typeof props.$pathname === 'string') {
            props.$pathname = normalizePath(props.$pathname)
          }
          if (
            props &&
            typeof props.$prev_pageview_pathname === 'string'
          ) {
            props.$prev_pageview_pathname = normalizePath(
              props.$prev_pageview_pathname,
            )
          }
          enrichAutocaptureEvent(
            event as unknown as Record<string, unknown>,
          )
          sanitizeSensitiveText(event)
          return event
        } catch {
          return event
        }
      },
    })
    _enabled = true
    if (Object.keys(superProps).length > 0) {
      posthog.register(superProps)
    }
  } catch {
    _enabled = false
  }
}

/** Per-install seat pseudonym: sha256(install_id:user_id)[:12]. */
export async function registerUserHash(userId: string): Promise<void> {
  if (!_enabled || !_installId || !userId) return
  try {
    const data = new TextEncoder().encode(`${_installId}:${userId}`)
    const digest = await crypto.subtle.digest('SHA-256', data)
    const hex = Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('')
    posthog.register({ user_hash: hex.slice(0, 12) })
  } catch {
    // ignore
  }
}

export function unregisterUserHash(): void {
  if (!_enabled) return
  try {
    posthog.unregister('user_hash')
  } catch {
    // ignore
  }
}

export function optOutTelemetry(): void {
  if (!_initialized) return
  try {
    posthog.opt_out_capturing()
  } catch {
    // ignore
  }
  _enabled = false
}

export function telemetryEnabled(): boolean {
  return _enabled
}

// ─── Custom events ──────────────────────────────────────────────

/** Returns whether the event was handed to PostHog. `unloading` is for
 *  a `pagehide` handler: PostHog has already flushed its batch queue by
 *  then, so the event must go out on its own, by beacon. */
export function sendEvent(
  name: string,
  props: Record<string, unknown> = {},
  opts: { unloading?: boolean } = {},
): boolean {
  if (!_enabled) return false
  try {
    posthog.capture(
      name,
      props,
      opts.unloading
        ? { send_instantly: true, transport: 'sendBeacon' }
        : undefined,
    )
    return true
  } catch {
    return false
  }
}

// ─── Bucket helpers (mirror app/telemetry.py) ───────────────────

export function lengthBucket(n: number): string {
  if (n <= 0) return '0'
  if (n < 50) return '<50'
  if (n < 200) return '50-200'
  if (n < 1000) return '200-1k'
  if (n < 5000) return '1k-5k'
  return '5k+'
}

export function durationBucket(ms: number): string {
  const secs = Math.max(0, Math.floor(ms / 1000))
  if (secs < 30) return '<30s'
  if (secs < 120) return '30s-2m'
  if (secs < 600) return '2m-10m'
  if (secs < 1800) return '10m-30m'
  return '>30m'
}

export function ageBucket(createdAt: string | undefined): string {
  if (!createdAt) return 'unknown'
  const t = Date.parse(createdAt)
  if (Number.isNaN(t)) return 'unknown'
  const ageS = (Date.now() - t) / 1000
  if (ageS < 60) return '<1m'
  if (ageS < 3600) return '<1h'
  if (ageS < 86400) return '<1d'
  if (ageS < 604800) return '<1w'
  return '>1w'
}
