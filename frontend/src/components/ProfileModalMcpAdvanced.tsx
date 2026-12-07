import { useTranslation } from 'react-i18next'

/**
 * The collapsed "Advanced settings" block of the config modal, styled
 * like the schedule form's advanced block (chevron + checkbox cards).
 * It holds choices most people never touch — currently "use this
 * computer's Claude Code MCP tools" (off by default). Separate from
 * the env-vars section (ProfileModalAdvanced), which keeps its own
 * place and style.
 */
export function ProfileModalMcpAdvanced({
  open,
  onToggle,
  loadGlobalMcp,
  onLoadGlobalMcpChange,
}: {
  open: boolean
  onToggle: () => void
  /** "Use this computer's Claude Code MCP tools" — Profile.load_global_mcp. */
  loadGlobalMcp: boolean
  onLoadGlobalMcpChange: (v: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <div data-testid="profile-mcp-advanced">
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
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M9 5l7 7-7 7"
          />
        </svg>
        {t('profiles.advanced')}
      </button>
      {open && (
        <div className="mt-2 space-y-2">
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
        </div>
      )}
    </div>
  )
}
