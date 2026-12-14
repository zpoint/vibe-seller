import { useTranslation } from 'react-i18next'
import { ProfileModalModelCombobox } from './ProfileModalModelCombobox'
import type { ModelListStatus } from './ProfileModalModelCombobox'
import { ModelBadges } from './ModelBadges'
import { DocsHelpLink } from './ui/DocsHelpLink'
import type { DynamicModel } from '../hooks/useModelSourceModels'
import { effectiveWindowLabel } from './contextWindow'

/** The Model field of the AI profile modal.
 *
 *  Two shapes, by preset:
 *
 *  - a preset that declares a ``model_source`` (a live catalog, e.g.
 *    OpenRouter) gets ONE combobox — the model field itself. Typing
 *    filters the live list in a dropdown, picking fills the field,
 *    any free-typed id is accepted. Its three states: LOADING (the
 *    same editable field; the dropdown shows a loading row), LOADED
 *    (the filtered list) and FAILED (a plain free-text field with the
 *    failed hint — never chips). Under the field, the CURRENT
 *    model's display name + context/vision badges show whenever its
 *    id is in the loaded list — picked, typed or pasted — so the
 *    details survive choosing.
 *
 *  - a preset with a short static list keeps the quick-fill chips
 *    with context/vision badges above an editable text field.
 *
 *  Extracted from ProfileModal.tsx to keep that file under the
 *  800-line limit (same reason ProfileModalPresets / Links /
 *  Advanced were extracted).
 */

export interface ChipModelOption {
  id: string
  label: string
  context?: string
  vision?: boolean
}

const MODEL_INPUT_ID = 'profile-model-input'

export function ProfileModalModel({
  currentModel,
  onType,
  onPickChip,
  onPickDynamic,
  chipOptions,
  dynamicSource,
  dynamicModels,
  dynamicFailed,
  dynamicLoading,
  maxContextValue,
}: {
  currentModel: string
  onType: (value: string) => void
  onPickChip: (option: ChipModelOption) => void
  onPickDynamic: (model: DynamicModel) => void
  chipOptions: ChipModelOption[]
  dynamicSource: boolean
  dynamicModels: DynamicModel[] | null
  dynamicFailed: boolean
  dynamicLoading: boolean
  maxContextValue: string
}) {
  const { t } = useTranslation()
  // The current model's live-catalog entry — matched by id, so it
  // covers picked, typed and pasted ids alike. Not in the list (or
  // the list hasn't loaded/failed)? No details — never guess.
  const currentDetails =
    dynamicModels?.find((m) => m.id === currentModel) ?? null

  if (dynamicSource) {
    const status: ModelListStatus = dynamicLoading
      ? 'loading'
      : dynamicFailed
        ? 'failed'
        : 'ready'
    return (
      <div>
        <label
          htmlFor={MODEL_INPUT_ID}
          className="block text-sm font-medium text-gray-700 mb-1"
        >
          {t('profiles.model')}
        </label>
        <ProfileModalModelCombobox
          value={currentModel}
          onChange={onType}
          models={dynamicModels ?? []}
          status={status}
          onPick={onPickDynamic}
          inputId={MODEL_INPUT_ID}
        />
        {currentDetails && (
          <div
            className="flex items-center gap-1.5 mt-1"
            data-testid="model-details"
          >
            {/* The display name makes the id recognisable — the whole
                point of the detail line — before the badges. */}
            <span className="text-xs text-gray-500 truncate">
              {currentDetails.name}
            </span>
            <ModelBadges model={currentDetails} />
          </div>
        )}
        <p
          className={`text-xs mt-1 ${
            status === 'failed' ? 'text-amber-600' : 'text-gray-500'
          }`}
        >
          {status === 'loading' ? (
            t('profiles.modelSearchLoading')
          ) : status === 'failed' ? (
            <>
              {t('profiles.modelSearchFailed')}{' '}
              <DocsHelpLink topic="modelPickerFailed" />
            </>
          ) : (
            t('profiles.modelSearchHint')
          )}
        </p>
      </div>
    )
  }

  return (
    <div>
      <label className="block text-sm font-medium text-gray-700 mb-1">
        {t('profiles.model')}
      </label>
      {chipOptions.length > 0 && (
        <div className="flex flex-wrap gap-2 mb-2">
          {chipOptions.map((m) => {
            const active = currentModel === m.id
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => onPickChip(m)}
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
                    maxContextValue,
                  )
                  return (
                    win && (
                      <span
                        title={t('profiles.contextBadgeTitle')}
                        data-testid={`context-badge-${m.id}`}
                        className={`text-[10px] px-1 rounded ${
                          active
                            ? 'bg-indigo-500'
                            : 'bg-gray-200 text-gray-600'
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
      {chipOptions.length > 0 && (
        <p className="text-xs text-gray-500 mb-2">
          {t('profiles.contextBadgeHint')}
        </p>
      )}
      <input
        type="text"
        value={currentModel}
        onChange={(e) => onType(e.target.value)}
        className="w-full px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
        placeholder={t('profiles.modelPlaceholder')}
      />
    </div>
  )
}
