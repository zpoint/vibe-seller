import { useTranslation } from 'react-i18next'
import { WINDOW_KEY } from './contextWindow'
import { SecretReveal } from './SecretReveal'

type EnvRow = { key: string; value: string }

/** Client-side mirror of the server's env-key classifier (name-based):
 *  a row whose KEY names a credential holds a MASK on edit — that is
 *  the row an admin may want to reveal. */
const looksSecretKey = (key: string) =>
  /token|key|secret|password|credential/i.test(key)

/** The collapsible "Advanced settings" section of the config modal,
 *  styled like the schedule form's advanced block (chevron + label,
 *  checkbox cards inside). It holds the rarely-touched choices: the
 *  "use this computer's Claude Code MCP tools" toggle (off by default
 *  — most people never need it) and every env row not promoted to a
 *  primary field. The context-window row is marked invalid while a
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
  loadGlobalMcp,
  onLoadGlobalMcpChange,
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
  /** "Use this computer's Claude Code MCP tools" — Profile.load_global_mcp. */
  loadGlobalMcp: boolean
  onLoadGlobalMcpChange: (v: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <div data-testid="profile-advanced">
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex items-center gap-1 text-sm font-medium text-gray-700 hover:text-gray-900"
      >
        <svg
          className={`w-4 h-4 text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
        {t('profiles.advancedEnv')}
        {rows.length > 0 && (
          <span className="ml-1 text-xs text-gray-400">
            {t('profiles.advancedCount', { count: rows.length })}
          </span>
        )}
      </button>

      {open && (
        <div className="mt-2 space-y-2">
          {/* Load global MCP — off by default; only people who know they
              want their Claude Code MCP tools in tasks expand for it. */}
          <label
            className="flex items-start gap-2 p-2 border border-gray-200 rounded-lg cursor-pointer hover:bg-gray-50"
            data-testid="load-global-mcp-toggle"
          >
            <input
              type="checkbox"
              className="mt-1"
              checked={loadGlobalMcp}
              onChange={(e) => onLoadGlobalMcpChange(e.target.checked)}
            />
            <div className="flex-1">
              <div className="text-sm font-medium text-gray-900">
                {t('profiles.loadGlobalMcp')}
              </div>
              <div className="text-xs text-gray-500">
                {t('profiles.loadGlobalMcpHint')}
              </div>
            </div>
          </label>

          <p className="text-xs text-gray-500">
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
            className="text-sm text-indigo-600 hover:text-indigo-700 font-medium"
          >
            + {t('profiles.addVariable')}
          </button>
        </div>
      )}
    </div>
  )
}
