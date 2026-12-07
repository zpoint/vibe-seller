import { useTranslation } from 'react-i18next'
import { WINDOW_KEY } from './contextWindow'
import { SecretReveal } from './SecretReveal'

type EnvRow = { key: string; value: string }

/** Client-side mirror of the server's env-key classifier (name-based):
 *  a row whose KEY names a credential holds a MASK on edit — that is
 *  the row an admin may want to reveal. */
const looksSecretKey = (key: string) =>
  /token|key|secret|password|credential/i.test(key)

/** The collapsible "Advanced environment variables" section of the
 *  config modal: every env row not promoted to a primary field.
 *  Extracted from ProfileModal.tsx to keep that file under the
 *  800-line limit. The context-window row is marked invalid while a
 *  non-Claude model has no usable window (`windowMissing`). */
export function ProfileModalAdvanced({
  rows,
  open,
  onToggle,
  onKeyChange,
  onValueChange,
  onRemove,
  onAdd,
  windowMissing,
  revealProfileId,
}: {
  rows: Array<{ row: EnvRow; idx: number }>
  open: boolean
  onToggle: () => void
  onKeyChange: (idx: number, key: string) => void
  onValueChange: (idx: number, value: string) => void
  onRemove: (idx: number) => void
  onAdd: () => void
  windowMissing: boolean
  /** Set (admin, editing) to offer Show/Copy on masked secret rows. */
  revealProfileId?: string
}) {
  const { t } = useTranslation()
  return (
    <div className="border rounded-lg">
      <button
        type="button"
        onClick={onToggle}
        className="w-full flex items-center justify-between px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 rounded-lg"
      >
        <span>
          {t('profiles.advancedEnv')}
          {rows.length > 0 && (
            <span className="ml-2 text-xs text-gray-400">
              {t('profiles.advancedCount', { count: rows.length })}
            </span>
          )}
        </span>
        <span className={`transition-transform ${open ? 'rotate-90' : ''}`}>
          &#8250;
        </span>
      </button>

      {open && (
        <div className="px-3 pb-3 pt-1 border-t">
          <p className="text-xs text-gray-500 mb-2">
            {t('profiles.advancedEnvHint')}
          </p>
          {rows.length === 0 ? (
            <p className="text-sm text-gray-500 italic">
              {t('profiles.noVariables')}
            </p>
          ) : (
            <div className="space-y-2">
              {rows.map(({ row, idx }) => {
                const invalid = row.key === WINDOW_KEY && windowMissing
                return (
                  <div key={idx} className="flex gap-2 items-center">
                    <input
                      type="text"
                      placeholder="KEY"
                      value={row.key}
                      onChange={(e) => onKeyChange(idx, e.target.value)}
                      className="flex-1 px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                    />
                    <input
                      type="text"
                      placeholder={
                        row.key === WINDOW_KEY
                          ? t('profiles.windowPlaceholder')
                          : 'value'
                      }
                      value={row.value}
                      onChange={(e) => onValueChange(idx, e.target.value)}
                      aria-invalid={invalid}
                      className={`flex-[2] px-3 py-2 border rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 ${
                        invalid ? 'border-red-400 bg-red-50' : ''
                      }`}
                    />
                    {revealProfileId && looksSecretKey(row.key) && (
                      <SecretReveal
                        resource="profile"
                        id={revealProfileId}
                        field={row.key}
                        compact
                      />
                    )}
                    <button
                      onClick={() => onRemove(idx)}
                      className="px-3 py-2 text-red-600 hover:text-red-700 hover:bg-red-50 rounded-lg transition-colors"
                      title={t('common.remove')}
                    >
                      &times;
                    </button>
                  </div>
                )
              })}
            </div>
          )}
          <button
            onClick={onAdd}
            className="mt-2 text-sm text-indigo-600 hover:text-indigo-700 font-medium"
          >
            + {t('profiles.addVariable')}
          </button>
        </div>
      )}
    </div>
  )
}
