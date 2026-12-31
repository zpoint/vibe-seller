import { useTranslation } from 'react-i18next'

/** The sign-in step of a custom MCP server: first the button, then the
 *  wait for the person on the vendor's page. */
export function McpSignInBox({
  label,
  waiting,
  url,
  onOpen,
  onCancel,
}: {
  label: string
  waiting: boolean
  /** The vendor's page, once we have it. */
  url: string | null
  onOpen: () => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="mt-3 border border-gray-200 rounded-lg p-3" data-testid="custom-mcp-sign-in">
      <p className="text-sm font-semibold">
        {t(waiting ? 'customMcp.signIn.waiting' : 'customMcp.signIn.needed', { name: label })}
      </p>
      <p className="text-sm text-gray-600 mt-1 mb-3">
        {waiting ? (
          <>
            {t('customMcp.signIn.noPage')}{' '}
            {url && (
              <a
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-indigo-600 hover:underline"
                data-testid="custom-mcp-sign-in-again"
              >
                {t('customMcp.signIn.openAgain')}
              </a>
            )}
          </>
        ) : t('customMcp.signIn.how')}
      </p>
      <div className="flex items-center gap-2">
        {!waiting && (
          <button
            type="button"
            data-testid="custom-mcp-sign-in-open"
            onClick={onOpen}
            className="px-3 py-1.5 bg-indigo-600 text-white rounded text-sm hover:bg-indigo-700"
          >
            {t('customMcp.signIn.open')}
          </button>
        )}
        <button
          type="button"
          data-testid="custom-mcp-sign-in-cancel"
          onClick={onCancel}
          className="px-3 py-1.5 border border-gray-300 rounded text-sm hover:bg-gray-50"
        >
          {t('common.cancel')}
        </button>
      </div>
    </div>
  )
}
