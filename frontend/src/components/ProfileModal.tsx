import { useState, useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api'
import { ApiKeyEyeButton } from './ApiKeyEyeButton'
import { ProfileModalLinks } from './ProfileModalLinks'
import { ProfileModalPresets } from './ProfileModalPresets'
import { effectiveWindowLabel } from './contextWindow'
import { localizePresets } from './presetI18n'
import { SecretReveal } from './SecretReveal'
import { validationFailureMessage } from '../lib/validationSentence'

interface Profile {
  id: string
  name: string
  description: string
  env: Record<string, string>
  load_global_mcp?: boolean
}

interface ModelOption {
  id: string
  label: string
  context?: string
  vision?: boolean
  i18n?: Record<string, { label?: string }>
}

interface ProviderPreset {
  name: string
  description: string
  env: Record<string, string>
  load_global_mcp?: boolean
  models?: ModelOption[]
  // Presets sharing a `group` (e.g. "Alibaba Cloud", "GLM") collapse
  // into one top-level button that reveals its `variant` sub-buttons.
  group?: string
  variant?: string
  purchase_url?: string
  guide_url?: Record<string, string>
  // Per-language display text from the catalog ({zh: {name, ...}}).
  i18n?: Record<string, Partial<Record<'name' | 'group' | 'variant', string>>>
}

interface ProfileModalProps {
  isOpen: boolean
  onClose: () => void
  onSave: (
    profile: Profile,
    opts: { setAsDefault: boolean }
  ) => void | Promise<void>
  editingProfile?: Profile
  /** Admins get the Show/Copy reveal buttons next to masked secrets
   *  (members never read a stored secret — they may only overwrite). */
  isAdmin?: boolean
}

// The three fields worth promoting to the top of the form. Everything
// else (timeouts, per-tier model overrides, CLAUDE_CODE_* flags) is
// preset-filled noise the user rarely touches, so it lives collapsed.
const BASE_URL_KEY = 'ANTHROPIC_BASE_URL'
const MODEL_KEY = 'ANTHROPIC_MODEL'
const MAX_CONTEXT_KEY = 'CLAUDE_CODE_MAX_CONTEXT_TOKENS'
// Claude Code accepts either token env var; presets seed AUTH_TOKEN.
const API_KEY_CANDIDATES = ['ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY']
// The per-tier model aliases a preset points at the flagship. When the
// user switches the main model, every slot that mirrored the previous
// main value follows it (so e.g. Kimi's all-same slots stay coherent),
// while a distinct fast/haiku tier (e.g. deepseek-flash) is left be.
// ANTHROPIC_SMALL_FAST_MODEL is legacy but kept so editing an older
// profile that still sets it stays coherent.
const MODEL_TIER_KEYS = [
  'ANTHROPIC_DEFAULT_OPUS_MODEL',
  'ANTHROPIC_DEFAULT_SONNET_MODEL',
  'ANTHROPIC_DEFAULT_HAIKU_MODEL',
  'ANTHROPIC_DEFAULT_FABLE_MODEL',
  'ANTHROPIC_SMALL_FAST_MODEL',
  'CLAUDE_CODE_SUBAGENT_MODEL',
]
// For a from-scratch (Custom) profile the Advanced section is otherwise
// empty; we seed it with the keys presets commonly set so the user only
// fills values. Blank rows are dropped on save, so leaving any untouched
// is fine. (Excludes the promoted primary fields: base URL, model, key.)
const CUSTOM_ENV_TEMPLATE = [
  'API_TIMEOUT_MS',
  'ANTHROPIC_DEFAULT_SONNET_MODEL',
  'ANTHROPIC_DEFAULT_OPUS_MODEL',
  'ANTHROPIC_DEFAULT_HAIKU_MODEL',
  'ANTHROPIC_DEFAULT_FABLE_MODEL',
  'CLAUDE_CODE_SUBAGENT_MODEL',
]

type EnvRow = { key: string; value: string }

/** Client-side mirror of the server's env-key classifier (name-based):
 *  a row whose KEY names a credential holds a MASK on edit — that is
 *  the row an admin may want to reveal. */
const looksSecretKey = (key: string) =>
  /token|key|secret|password|credential/i.test(key)

export function ProfileModal({
  isOpen,
  onClose,
  onSave,
  editingProfile,
  isAdmin = false,
}: ProfileModalProps) {
  if (!isOpen) return null

  return (
    <div className="fixed inset-0 bg-black/50 flex items-end sm:items-center justify-center z-50 sm:p-4">
      <ProfileForm
        key={editingProfile?.id ?? '__new__'}
        editingProfile={editingProfile}
        onClose={onClose}
        onSave={onSave}
        isAdmin={isAdmin}
      />
    </div>
  )
}

/** Inner form component — remounted via key prop when profile changes. */
function ProfileForm({
  editingProfile,
  onClose,
  onSave,
  isAdmin = false,
}: {
  editingProfile?: Profile
  onClose: () => void
  onSave: (
    profile: Profile,
    opts: { setAsDefault: boolean }
  ) => void | Promise<void>
  isAdmin?: boolean
}) {
  const { t, i18n } = useTranslation()

  const [name, setName] = useState(editingProfile?.name ?? '')
  // Track manual name edits so auto-naming ("Kimi - K3") never
  // clobbers a name the user typed; editing an existing profile starts
  // "edited" so we never rename it out from under them.
  const [nameEdited, setNameEdited] = useState(!!editingProfile)
  const [envVars, setEnvVars] = useState<EnvRow[]>(
    editingProfile
      ? Object.entries(editingProfile.env).map(([k, v]) => ({ key: k, value: v }))
      : []
  )
  const [loadGlobalMcp, setLoadGlobalMcp] = useState(
    editingProfile?.load_global_mcp ?? false
  )
  const [rawPresets, setPresets] = useState<Record<string, ProviderPreset>>(
    {},
  )
  // Display strings follow the UI language; the server copy is English.
  const presets = useMemo(
    () => localizePresets(rawPresets, i18n.language),
    [rawPresets, i18n.language],
  )
  const [selectedPreset, setSelectedPreset] = useState('')
  // Which grouped provider's variant row is expanded (e.g. "Alibaba
  // Cloud"). Empty when a standalone/custom top-level entry is active.
  const [selectedGroup, setSelectedGroup] = useState('')
  const [error, setError] = useState('')
  // Default to on: the whole point is to save the extra click.
  const [setAsDefault, setSetAsDefault] = useState(true)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [showApiKey, setShowApiKey] = useState(false)
  const [validating, setValidating] = useState(false)

  // Fetch provider presets once on mount
  useEffect(() => {
    let cancelled = false
    fetch('/api/profiles/presets', { credentials: 'include' })
      .then((r) => r.json())
      .then((data) => {
        if (!cancelled) setPresets(data.presets || {})
      })
      .catch(() => {})
    return () => { cancelled = true }
  }, [])

  // Which env var holds the API key for this profile: prefer an
  // existing AUTH_TOKEN/API_KEY row, else default to AUTH_TOKEN.
  const apiKeyName = useMemo(() => {
    for (const candidate of API_KEY_CANDIDATES) {
      if (envVars.some((e) => e.key === candidate)) return candidate
    }
    return API_KEY_CANDIDATES[0]
  }, [envVars])

  const getEnvValue = (key: string) =>
    envVars.find((e) => e.key === key)?.value ?? ''

  const setEnvValue = (key: string, value: string) => {
    setEnvVars((prev) => {
      const idx = prev.findIndex((e) => e.key === key)
      if (idx >= 0) {
        const next = [...prev]
        next[idx] = { ...next[idx], value }
        return next
      }
      return [...prev, { key, value }]
    })
  }

  // Advanced rows = everything not surfaced as a primary field. Carry
  // the original index so edits/removes hit the right envVars entry.
  const primaryKeys = new Set([BASE_URL_KEY, MODEL_KEY, apiKeyName])
  const advancedRows = envVars
    .map((row, idx) => ({ row, idx }))
    .filter(({ row }) => !primaryKeys.has(row.key))

  // Which built-in preset (if any) this config's base URL matches —
  // drives the model dropdown for both preset-created and edited
  // profiles. A custom base URL matches nothing → free-text model only.
  const matchedPreset = useMemo(() => {
    const base = (
      envVars.find((e) => e.key === BASE_URL_KEY)?.value ?? ''
    ).trim()
    if (!base) return undefined
    return Object.values(presets).find(
      (p) => (p.env?.ANTHROPIC_BASE_URL ?? '') === base
    )
  }, [presets, envVars])
  const modelOptions = matchedPreset?.models ?? []
  const currentModel = getEnvValue(MODEL_KEY)

  const applyAutoName = (modelLabel: string) => {
    if (nameEdited) return
    const provider = matchedPreset?.name
    if (provider && modelLabel) setName(`${provider} - ${modelLabel}`)
  }

  // Switch the main model, dragging along any per-tier alias that
  // mirrored the previous main value (see MODEL_TIER_KEYS) so a
  // provider whose slots are all-the-same stays coherent.
  const syncModel = (newModel: string) => {
    setEnvVars((prev) => {
      const oldModel = prev.find((e) => e.key === MODEL_KEY)?.value ?? ''
      let found = false
      const next = prev.map((row) => {
        if (row.key === MODEL_KEY) {
          found = true
          return { ...row, value: newModel }
        }
        if (
          MODEL_TIER_KEYS.includes(row.key) &&
          oldModel !== '' &&
          row.value === oldModel
        ) {
          return { ...row, value: newModel }
        }
        return row
      })
      if (!found) next.push({ key: MODEL_KEY, value: newModel })
      return next
    })
  }

  // Chips are a quick-fill for the always-editable model text field.
  const chooseModel = (opt: ModelOption) => {
    syncModel(opt.id)
    applyAutoName(opt.label)
  }

  const applyPreset = (presetId: string) => {
    const preset = presets[presetId]
    if (!preset) return

    setSelectedPreset(presetId)
    setSelectedGroup(preset.group ?? '')
    setLoadGlobalMcp(preset.load_global_mcp ?? false)
    setError('')
    setShowAdvanced(false)
    setNameEdited(false)

    // Fill all env vars from preset + empty ANTHROPIC_AUTH_TOKEN row
    const vars = Object.entries(preset.env).map(([k, v]) => ({ key: k, value: v }))
    vars.push({ key: 'ANTHROPIC_AUTH_TOKEN', value: '' })
    setEnvVars(vars)

    // Auto-name "Provider - <default model label>".
    const defaultModel = preset.env.ANTHROPIC_MODEL ?? ''
    const label =
      preset.models?.find((m) => m.id === defaultModel)?.label ?? defaultModel
    setName(label ? `${preset.name} - ${label}` : preset.name)
  }

  // Top-level provider entries + the variant rows live in
  // ProfileModalPresets (extracted to keep this file under the
  // 800-line limit).

  const selectCustom = () => {
    setSelectedPreset('custom')
    setSelectedGroup('')
    setName('')
    setNameEdited(false)
    setLoadGlobalMcp(false)
    setError('')
    // Seed the common env keys (empty) so Advanced isn't blank — the
    // user just fills values; blanks are dropped on save. Reveal it.
    setEnvVars([
      { key: 'ANTHROPIC_AUTH_TOKEN', value: '' },
      { key: BASE_URL_KEY, value: '' },
      { key: MODEL_KEY, value: '' },
      ...CUSTOM_ENV_TEMPLATE.map((key) => ({ key, value: '' })),
    ])
    setShowAdvanced(true)
  }

  const addEnvVar = () => {
    setEnvVars([...envVars, { key: '', value: '' }])
    setShowAdvanced(true)
  }

  const updateEnvKey = (idx: number, newKey: string) => {
    const updated = [...envVars]
    updated[idx].key = newKey
    setEnvVars(updated)
  }

  const updateEnvValue = (idx: number, newValue: string) => {
    const updated = [...envVars]
    updated[idx].value = newValue
    setEnvVars(updated)
  }

  const removeEnv = (idx: number) => {
    setEnvVars(envVars.filter((_, i) => i !== idx))
  }

  const buildEnv = (): Record<string, string> => {
    const env: Record<string, string> = {}
    envVars.forEach(({ key, value }) => {
      // Drop blank-valued rows: the Custom template and any cleared
      // preset key count as "not set" rather than persisting an empty.
      if (key.trim() && value.trim()) env[key.trim()] = value
    })
    return env
  }

  const apiKeyMissing = !getEnvValue(apiKeyName).trim()
  // A preset base URL can ship a {Placeholder} (e.g. Alibaba's
  // {WorkspaceId}); it must be replaced before the profile is usable.
  const basePlaceholder = getEnvValue(BASE_URL_KEY).match(/\{[^}]+\}/)?.[0] ?? ''
  const baseHasPlaceholder = !!basePlaceholder
  const canSubmit =
    !!name.trim() && !apiKeyMissing && !baseHasPlaceholder && !validating
  // Why the Create/Save button is disabled — surfaced as a tooltip so a
  // disabled button is never a dead end the user can't explain.
  const submitHint = !name.trim()
    ? t('profiles.nameRequired')
    : apiKeyMissing
      ? t('profiles.apiKeyRequired')
      : baseHasPlaceholder
        ? t('profiles.baseUrlPlaceholder', { placeholder: basePlaceholder })
        : ''

  const handleSave = async () => {
    setError('')
    if (!name.trim()) {
      setError(t('profiles.nameRequired') || 'Profile name is required')
      return
    }
    if (apiKeyMissing) {
      setError(t('profiles.apiKeyRequired') || 'API key is required')
      return
    }
    if (baseHasPlaceholder) {
      setError(
        t('profiles.baseUrlPlaceholder', { placeholder: basePlaceholder })
      )
      return
    }

    const env = buildEnv()

    // Gate: probe the endpoint before persisting. An unreachable base
    // URL, a wrong key, or a retired model id fails here rather than on
    // the next agent run. When EDITING, the form holds the server's
    // masks for untouched secrets — name the profile so the server
    // restores them against the stored env before probing (a create
    // probe carries the real key the user just typed).
    setValidating(true)
    try {
      const res = await api.post('/api/profiles/validate', {
        env,
        ...(editingProfile ? { profile_id: editingProfile.id } : {}),
      })
      if (!res.ok) {
        // Keyed-native-Claude outcomes show their plain sentence
        // ALONE; other failures keep the prefix + provider message.
        setError(
          validationFailureMessage(
            t,
            i18n,
            res.code,
            !!getEnvValue(BASE_URL_KEY).trim(),
            res.error,
          ),
        )
        // The usual culprit (base URL) lives in Advanced — reveal it.
        setShowAdvanced(true)
        return
      }
    } catch (e) {
      setError(
        `${t('profiles.validationError')}: ${(e as Error).message}`.trim()
      )
      return
    } finally {
      setValidating(false)
    }

    // Persist. onSave may throw (e.g. a 400) — keep the
    // modal open and surface the reason.
    try {
      await onSave(
        {
          id:
            editingProfile?.id ||
            name
              .toLowerCase()
              .replace(/[^a-z0-9]+/g, '-')
              .replace(/^-+|-+$/g, ''),
          name: name.trim(),
          description: '',
          env,
          load_global_mcp: loadGlobalMcp,
        },
        { setAsDefault: editingProfile ? false : setAsDefault }
      )
      onClose()
    } catch (e) {
      setError((e as Error).message || 'Save failed')
    }
  }

  return (
    <div className="bg-white rounded-t-2xl sm:rounded-lg shadow-xl w-full sm:max-w-2xl max-h-[90vh] overflow-y-auto">
      <div className="p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-xl font-semibold">
            {editingProfile
              ? t('profiles.editTitle')
              : t('profiles.createTitle')}
          </h2>
          <button
            onClick={onClose}
            className="text-gray-500 hover:text-gray-700 text-2xl leading-none"
          >
            &times;
          </button>
        </div>

        <p className="text-sm text-gray-500 mb-2">{t('profiles.modalHint')}</p>

        {error && (
          <div className="mb-4 p-3 bg-red-100 text-red-700 rounded whitespace-pre-wrap break-words">
            {error}
          </div>
        )}

        <div className="space-y-4">
          {/* Provider preset selector — only when creating. Grouped
              providers (Alibaba Cloud, GLM) show a variant sub-row. */}
          {!editingProfile && Object.keys(presets).length > 0 && (
            <ProfileModalPresets
              presets={presets}
              selectedPreset={selectedPreset}
              selectedGroup={selectedGroup}
              setSelectedGroup={setSelectedGroup}
              applyPreset={applyPreset}
              selectCustom={selectCustom}
            />
          )}

          {/* Profile Name */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              {t('profiles.profileName')}
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => {
                setName(e.target.value)
                setNameEdited(true)
              }}
              className="w-full px-3 py-2 border rounded-lg focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
              placeholder={t('profiles.namePlaceholder')}
            />
          </div>

          {/* API Key — the one required credential, front and center.
              On edit the field holds the server's mask (**** + last
              4); leaving it untouched keeps the stored key, typing a
              new value replaces it. Admins can Show/Copy the stored
              key via the reveal endpoint. The buttons live OUTSIDE the
              <label>: a button inside a label loses its accessible
              name and hijacks the label's click target. */}
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
              <label className="block text-sm font-medium text-gray-700">
                {t('profiles.apiKey')} <span className="text-red-500">*</span>
              </label>
              {isAdmin && editingProfile && (
                <SecretReveal
                  resource="profile"
                  id={editingProfile.id}
                  field={apiKeyName}
                  compact
                />
              )}
            </div>
            <div className="relative">
              <input
                type={showApiKey ? 'text' : 'password'}
                value={getEnvValue(apiKeyName)}
                onChange={(e) => setEnvValue(apiKeyName, e.target.value)}
                autoComplete="off"
                className={`w-full px-3 py-2 pr-10 border rounded-lg focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 ${
                  apiKeyMissing ? 'border-red-300' : ''
                }`}
                placeholder={t('profiles.apiKeyPlaceholder')}
              />
              <ApiKeyEyeButton
                visible={showApiKey}
                onToggle={() => setShowApiKey((v) => !v)}
                showLabel={t('profiles.showApiKey')}
                hideLabel={t('profiles.hideApiKey')}
              />
            </div>
            <ProfileModalLinks
              purchaseUrl={(presets[selectedPreset] ?? matchedPreset)?.purchase_url}
              guideUrl={(presets[selectedPreset] ?? matchedPreset)?.guide_url}
            />
          </div>

          {/* Model — always an editable text field; the chips (with
              context/vision badges) are quick-fill shortcuts. Clicking a
              chip fills the field; typing your own value clears the chip
              highlight. */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              {t('profiles.model')}
            </label>
            {modelOptions.length > 0 && (
              <div className="flex flex-wrap gap-2 mb-2">
                {modelOptions.map((m) => {
                  const active = currentModel === m.id
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => chooseModel(m)}
                      className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors flex items-center gap-1.5 ${
                        active
                          ? 'bg-indigo-600 text-white'
                          : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                      }`}
                    >
                      <span>{m.label}</span>
                      {(() => {
                        const win = effectiveWindowLabel(
                          m.id,
                          m.context,
                          getEnvValue(MAX_CONTEXT_KEY),
                        )
                        return (
                          win && (
                            <span
                              title={t('profiles.contextBadgeTitle')}
                              data-testid={`context-badge-${m.id}`}
                              className={`text-[10px] px-1 rounded ${
                                active ? 'bg-indigo-500' : 'bg-gray-200 text-gray-600'
                              }`}
                            >
                              {win}
                            </span>
                          )
                        )
                      })()}
                      {m.vision === true && (
                        <span
                          className={`text-[10px] px-1 rounded ${
                            active
                              ? 'bg-indigo-500'
                              : 'bg-emerald-100 text-emerald-700'
                          }`}
                        >
                          {t('profiles.vision')}
                        </span>
                      )}
                      {m.vision === false && (
                        <span
                          className={`text-[10px] px-1 rounded ${
                            active ? 'bg-indigo-500' : 'bg-gray-200 text-gray-500'
                          }`}
                        >
                          {t('profiles.textOnly')}
                        </span>
                      )}
                    </button>
                  )
                })}
              </div>
            )}
            {modelOptions.length > 0 && (
              <p className="text-xs text-gray-500 mb-2">
                {t('profiles.contextBadgeHint')}
              </p>
            )}
            <input
              type="text"
              value={currentModel}
              onChange={(e) => {
                syncModel(e.target.value)
                applyAutoName(e.target.value)
              }}
              className="w-full px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
              placeholder={t('profiles.modelPlaceholder')}
            />
          </div>

          {/* Base URL — turns red with a hint while an unfilled
              {placeholder} (e.g. {WorkspaceId}) is still in it. */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              {BASE_URL_KEY}
              {baseHasPlaceholder && <span className="text-red-500"> *</span>}
            </label>
            <input
              type="text"
              value={getEnvValue(BASE_URL_KEY)}
              onChange={(e) => setEnvValue(BASE_URL_KEY, e.target.value)}
              className={`w-full px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 ${
                baseHasPlaceholder ? 'border-red-400 bg-red-50' : ''
              }`}
              placeholder="https://api.example.com/anthropic"
            />
            {baseHasPlaceholder && (
              <p className="mt-1 text-xs text-red-600">
                {t('profiles.baseUrlPlaceholder', { placeholder: basePlaceholder })}
              </p>
            )}
          </div>

          {/* Advanced env vars — collapsed by default */}
          <div className="border rounded-lg">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="w-full flex items-center justify-between px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 rounded-lg"
            >
              <span>
                {t('profiles.advancedEnv')}
                {advancedRows.length > 0 && (
                  <span className="ml-2 text-xs text-gray-400">
                    {t('profiles.advancedCount', { count: advancedRows.length })}
                  </span>
                )}
              </span>
              <span className={`transition-transform ${showAdvanced ? 'rotate-90' : ''}`}>
                &#8250;
              </span>
            </button>

            {showAdvanced && (
              <div className="px-3 pb-3 pt-1 border-t">
                <p className="text-xs text-gray-500 mb-2">
                  {t('profiles.advancedEnvHint')}
                </p>
                {advancedRows.length === 0 ? (
                  <p className="text-sm text-gray-500 italic">
                    {t('profiles.noVariables')}
                  </p>
                ) : (
                  <div className="space-y-2">
                    {advancedRows.map(({ row, idx }) => (
                      <div key={idx} className="flex gap-2 items-center">
                        <input
                          type="text"
                          placeholder="KEY"
                          value={row.key}
                          onChange={(e) => updateEnvKey(idx, e.target.value)}
                          className="flex-1 px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                        />
                        <input
                          type="text"
                          placeholder="value"
                          value={row.value}
                          onChange={(e) => updateEnvValue(idx, e.target.value)}
                          className="flex-[2] px-3 py-2 border rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                        />
                        {isAdmin && editingProfile && looksSecretKey(row.key) && (
                          <SecretReveal
                            resource="profile"
                            id={editingProfile.id}
                            field={row.key}
                            compact
                          />
                        )}
                        <button
                          onClick={() => removeEnv(idx)}
                          className="px-3 py-2 text-red-600 hover:text-red-700 hover:bg-red-50 rounded-lg transition-colors"
                          title={t('common.remove')}
                        >
                          &times;
                        </button>
                      </div>
                    ))}
                  </div>
                )}
                <button
                  onClick={addEnvVar}
                  className="mt-2 text-sm text-indigo-600 hover:text-indigo-700 font-medium"
                >
                  + {t('profiles.addVariable')}
                </button>
              </div>
            )}
          </div>

          {/* Load Global MCP toggle */}
          <div className="flex items-center gap-3">
            <label className="relative inline-flex items-center cursor-pointer">
              <input
                type="checkbox"
                checked={loadGlobalMcp}
                onChange={(e) => setLoadGlobalMcp(e.target.checked)}
                className="sr-only peer"
              />
              <div className="w-9 h-5 bg-gray-200 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-indigo-300 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-indigo-600" />
            </label>
            <div>
              <span className="text-sm font-medium text-gray-700">
                {t('profiles.loadGlobalMcp')}
              </span>
              <p className="text-xs text-gray-500">
                {t('profiles.loadGlobalMcpHint')}
              </p>
            </div>
          </div>

          {/* Set-as-default — only when creating; saves the extra click */}
          {!editingProfile && (
            <div className="flex items-center gap-3">
              <label className="relative inline-flex items-center cursor-pointer">
                <input
                  type="checkbox"
                  checked={setAsDefault}
                  onChange={(e) => setSetAsDefault(e.target.checked)}
                  className="sr-only peer"
                />
                <div className="w-9 h-5 bg-gray-200 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-indigo-300 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-indigo-600" />
              </label>
              <div>
                <span className="text-sm font-medium text-gray-700">
                  {t('profiles.setAsDefault')}
                </span>
                <p className="text-xs text-gray-500">
                  {t('profiles.setAsDefaultHint')}
                </p>
              </div>
            </div>
          )}

          {/* Actions */}
          <div className="flex justify-end gap-3 pt-4 border-t">
            <button
              onClick={onClose}
              className="px-4 py-2 text-gray-700 hover:text-gray-900 hover:bg-gray-100 rounded-lg transition-colors"
            >
              {t('common.cancel')}
            </button>
            {/* Wrapper carries the tooltip: a disabled <button> doesn't
                reliably fire hover/title, so hovering the span explains
                why Create is blocked. */}
            <span title={!canSubmit ? submitHint : undefined}>
              <button
                onClick={handleSave}
                disabled={!canSubmit}
                title={!canSubmit ? submitHint : undefined}
                className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {validating
                  ? t('profiles.validating')
                  : editingProfile
                    ? t('common.save')
                    : t('common.create')}
              </button>
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}
