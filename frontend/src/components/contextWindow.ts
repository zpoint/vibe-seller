/** The context window Claude Code will actually use for a model under a
 *  profile's env, for the model chips' badge.
 *
 *  A model's documented window (`context` in the catalog, e.g. "1M") is
 *  not what Claude Code budgets with. Its own rule (src/utils/context.ts,
 *  CLI 2.1.3xx) for a third-party model, in order:
 *    1. `CLAUDE_CODE_MAX_CONTEXT_TOKENS` set -> that value;
 *    2. the id ends in `[1m]` -> 1,000,000;
 *    3. otherwise -> the 200K default.
 *  So `MiniMax-M3.1-Flash` and `MiniMax-M3.1-Flash[1m]` are the same model
 *  but a 200K and a 1M session. The badge shows the smaller of that window
 *  and the model's own, so it never promises more than either side allows.
 */
const DEFAULT_WINDOW = 200_000
const ONE_M = 1_000_000

export function parseWindow(text?: string | null): number | undefined {
  const m = text?.trim().match(/^(\d+(?:\.\d+)?)\s*([KkMm])?$/)
  if (!m) return undefined
  const n = parseFloat(m[1])
  const unit = m[2]?.toUpperCase()
  return Math.round(unit === 'M' ? n * ONE_M : unit === 'K' ? n * 1000 : n)
}

export function formatWindow(tokens: number): string {
  if (tokens >= ONE_M) {
    const m = Math.round((tokens / ONE_M) * 10) / 10
    return `${m}M`
  }
  return `${Math.round(tokens / 1000)}K`
}

export function claudeCodeWindow(
  modelId: string,
  maxContextTokens?: string,
): number {
  const override = parseInt(maxContextTokens ?? '', 10)
  if (!isNaN(override) && override > 0) return override
  if (/\[1m\]$/i.test(modelId.trim())) return ONE_M
  return DEFAULT_WINDOW
}

/** The auto-compact window a non-Claude profile must carry: without it
 *  Claude Code never compacts a `[1m]` model it does not know, and the
 *  task dies at the provider's limit. Mirrors app/ai/context_window.py
 *  (the server refuses the same profiles on save). */
export const WINDOW_KEY = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
export const MAX_CONTEXT_KEY = 'CLAUDE_CODE_MAX_CONTEXT_TOKENS'
export const MIN_WINDOW = 100_000

const ALIAS_TIER: Record<string, string> = {
  default: 'SONNET', best: 'OPUS', opusplan: 'OPUS',
  fable: 'FABLE', opus: 'OPUS', sonnet: 'SONNET', haiku: 'HAIKU',
}

export function isClaudeModel(modelId: string): boolean {
  const name = modelId.trim().toLowerCase().replace(/\[[^\]]*\]$/, '')
  return name.includes('claude') || name in ALIAS_TIER
}

/** The model a session runs: an alias resolves through its tier var,
 *  and no ANTHROPIC_MODEL at all means the sonnet tier. */
export function mainModel(env: Record<string, string>): string {
  const model = (env.ANTHROPIC_MODEL ?? '').trim()
  const tier = model ? ALIAS_TIER[model.toLowerCase()] : 'SONNET'
  if (tier) return (env[`ANTHROPIC_DEFAULT_${tier}_MODEL`] ?? '').trim() || model
  return model
}

/** True when `env` runs a non-Claude model with no usable window. */
export function windowMissing(env: Record<string, string>): boolean {
  const model = mainModel(env)
  if (!model || isClaudeModel(model)) return false
  const value = Number((env[WINDOW_KEY] ?? '').trim())
  return !(Number.isInteger(value) && value >= MIN_WINDOW)
}

/** The window a model id runs with: its catalog entry's (any preset),
 *  else 1M for a `[1m]` id, else unknown — never guessed. */
export function modelWindow(
  modelId: string,
  catalogs: Array<Array<{ id: string; window?: number }> | undefined>,
): number | undefined {
  const want = modelId.trim().toLowerCase()
  if (!want) return undefined
  for (const models of catalogs) {
    const hit = models?.find((m) => m.id.toLowerCase() === want)
    if (hit?.window) return hit.window
  }
  return /\[1m\]$/.test(want) ? ONE_M : undefined
}

/** Badge text for a chip, or undefined when nothing is known. */
export function effectiveWindowLabel(
  modelId: string,
  nativeContext: string | undefined,
  maxContextTokens?: string,
): string | undefined {
  const cc = claudeCodeWindow(modelId, maxContextTokens)
  const native = parseWindow(nativeContext)
  return formatWindow(native ? Math.min(cc, native) : cc)
}
