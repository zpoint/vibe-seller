/** Show provider-preset display strings in the UI's language.
 *
 *  Everything about a preset (values, links, and the translations of
 *  its name / group / variant and model labels) comes from the
 *  server's preset catalog, which syncs from the project's `main`,
 *  so a catalog update changes what users see without a frontend
 *  release. Each entry carries its English text plus an optional
 *  `i18n: {<lang>: {field: text}}`. This picks the field for the
 *  current language and falls back to the English text. No
 *  translation table lives in the frontend.
 */

type I18n<F extends string> = Partial<
  Record<string, Partial<Record<F, string>>>
>

interface LocalizablePreset {
  name: string
  group?: string
  variant?: string
  /** Base UI-language codes whose preset-row button leads with this
   *  preset (optional; a catalog without it keeps catalog order). */
  lead_languages?: string[]
  i18n?: I18n<'name' | 'group' | 'variant'>
  models?: { label: string; i18n?: I18n<'label'> }[]
}

/** `zh-CN` / `zh` -> `zh`; the catalog keys translations by base language. */
export function baseLang(language: string | undefined): string {
  return (language || 'en').split('-')[0].toLowerCase()
}

/** Return the presets with display strings in `language`. `group` stays
 *  the stable grouping key; its display text goes in `groupLabel`.
 *  Order: catalog order, except entries whose `lead_languages`
 *  includes the UI's base language move to the front (stably), so one
 *  catalog can lead with OpenRouter in English and DeepSeek in
 *  Chinese. */
export function localizePresets<P extends LocalizablePreset>(
  presets: Record<string, P>,
  language: string | undefined,
): Record<string, P & { groupLabel?: string }> {
  const lang = baseLang(language)
  const lead: string[] = []
  const rest: string[] = []
  for (const id of Object.keys(presets)) {
    ;(presets[id].lead_languages?.includes(lang) ? lead : rest).push(id)
  }
  const out: Record<string, P & { groupLabel?: string }> = {}
  for (const id of [...lead, ...rest]) {
    const p = presets[id]
    const tr = p.i18n?.[lang] ?? {}
    out[id] = {
      ...p,
      name: tr.name ?? p.name,
      variant: tr.variant ?? p.variant,
      groupLabel: tr.group ?? p.group,
      models: p.models?.map((m) => ({
        ...m,
        label: m.i18n?.[lang]?.label ?? m.label,
      })),
    }
  }
  return out
}
