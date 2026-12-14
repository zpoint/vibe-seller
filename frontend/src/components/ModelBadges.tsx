import { useTranslation } from 'react-i18next'
import type { DynamicModel } from '../hooks/useModelSourceModels'

/** Context-window + vision badges for a live-catalog model, shared by
 *  every place a model's metadata shows: the picker's dropdown rows
 *  and the current model's detail line under the model id field —
 *  same look before and after the model is chosen.
 */

/** 1,000,000 -> "1M"; 400,000 -> "400K". */
function formatContext(tokens?: number): string {
  if (!tokens || tokens <= 0) return ''
  if (tokens >= 1_000_000) {
    const m = tokens / 1_000_000
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M`
  }
  return `${Math.round(tokens / 1000)}K`
}

export function ModelBadges({ model }: { model: DynamicModel }) {
  const { t } = useTranslation()
  return (
    <span className="flex items-center gap-1 shrink-0">
      {model.context_length ? (
        <span
          className="text-[10px] px-1 rounded bg-gray-100 text-gray-600"
          title={t('profiles.contextBadgeTitle')}
        >
          {formatContext(model.context_length)}
        </span>
      ) : null}
      {model.vision === true && (
        <span className="text-[10px] px-1 rounded bg-emerald-100 text-emerald-700">
          {t('profiles.vision')}
        </span>
      )}
      {model.vision === false && (
        <span className="text-[10px] px-1 rounded bg-gray-100 text-gray-500">
          {t('profiles.textOnly')}
        </span>
      )}
    </span>
  )
}
