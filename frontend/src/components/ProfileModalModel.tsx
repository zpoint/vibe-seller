import { useTranslation } from 'react-i18next'
import { ProfileModalModelSearch } from './ProfileModalModelSearch'
import { ModelBadges } from './ModelBadges'
import type { DynamicModel } from '../hooks/useModelSourceModels'
import { effectiveWindowLabel } from './contextWindow'

/** The Model field of the AI profile modal.
 *
 *  Always an editable text field; above it, one of two quick-fill
 *  layers — the live searchable picker when the preset serves a
 *  catalog (``model_source``), else the preset's quick-fill chips with
 *  context/vision badges. A preset that declares a source has three
 *  explicit picker states: LOADING (the dropdown control itself,
 *  disabled, same size and position — never the chips, which are the
 *  FAILED fallback), LOADED (the dropdown) and FAILED (chips + hint).
 *  Under the id field, the CURRENT model's context/vision badges show
 *  whenever its id is in the loaded live list — picked, typed or
 *  pasted — so the details survive choosing. Extracted from
 *  ProfileModal.tsx to keep that file under the 800-line limit (same
 *  reason ProfileModalPresets / Links / Advanced were extracted).
 */

export interface ChipModelOption {
  id: string
  label: string
  context?: string
  vision?: boolean
}

export function ProfileModalModel({
  currentModel,
  onType,
  onPickChip,
  onPickDynamic,
  chipOptions,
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
  dynamicModels: DynamicModel[] | null
  dynamicFailed: boolean
  dynamicLoading: boolean
  maxContextValue: string
}) {
  const { t } = useTranslation()
  const dynamicReady = dynamicModels !== null && dynamicModels.length > 0
  // The current model's live-catalog entry — matched by id, so it
  // covers picked, typed and pasted ids alike. Not in the list (or
  // the list hasn't loaded/failed)? No details — never guess.
  const currentDetails =
    dynamicModels?.find((m) => m.id === currentModel) ?? null

  return (
    <div>
      <label className="block text-sm font-medium text-gray-700 mb-1">
        {t('profiles.model')}
      </label>
      {dynamicLoading && (
        <div className="mb-2">
          <ProfileModalModelSearch
            models={[]}
            value={currentModel}
            onPick={onPickDynamic}
            loading
          />
        </div>
      )}
      {dynamicReady && (
        <div className="mb-2">
          <ProfileModalModelSearch
            models={dynamicModels!}
            value={currentModel}
            onPick={onPickDynamic}
          />
          <p className="text-xs text-gray-500 mt-1">
            {t('profiles.modelSearchHint')}
          </p>
        </div>
      )}
      {dynamicFailed && (
        <p className="text-xs text-amber-600 mb-2">
          {t('profiles.modelSearchFailed')}
        </p>
      )}
      {chipOptions.length > 0 && !dynamicReady && !dynamicLoading && (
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
      {chipOptions.length > 0 && !dynamicReady && !dynamicLoading && (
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
      {currentDetails && (
        <div
          className="flex items-center gap-1.5 mt-1"
          data-testid="model-details"
        >
          <ModelBadges model={currentDetails} />
        </div>
      )}
    </div>
  )
}
