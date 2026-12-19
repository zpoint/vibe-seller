/**
 * Opening the hosted ads workspace (the vibe-ads console).
 *
 * vibe-seller knows nothing about the workspace beyond "a page you can
 * open": the server mints a one-time link with the installation's key
 * (`POST /api/ads/workspace-link`), and the page opens it in a new
 * window. Failures come back as stable codes in `detail.code`, which
 * the toast translates; anything else shows the server's own message.
 */
import { api } from '../api'
import type { DocsHelpTopic } from './docsHelp'

/**
 * Where the Ads API card's button goes when the workspace is not
 * available yet (no authorized store ever): the workspace introduction,
 * which today is the docs section of the same name. Swapping in a
 * dedicated introduction page later is this one value.
 */
export const ADS_WORKSPACE_INTRO_TOPIC: DocsHelpTopic = 'adsWorkspace'

export async function requestAdsWorkspaceUrl(): Promise<string> {
  const body = (await api.post('/api/ads/workspace-link', {})) as {
    url?: unknown
  }
  if (typeof body?.url !== 'string' || !body.url) {
    throw new Error('The ads workspace link was missing.')
  }
  return body.url
}

export function adsWorkspaceError(
  e: unknown,
  t: (key: string) => string,
): string {
  const detail = (e as { detail?: unknown } | null)?.detail
  const obj =
    detail && typeof detail === 'object'
      ? (detail as { code?: unknown; message?: unknown })
      : null
  if (obj?.code === 'ads_workspace_unavailable') {
    return t('ads.workspaceUnavailable')
  }
  if (obj?.code === 'ads_service_unavailable') {
    return t('ads.workspaceServiceUnavailable')
  }
  if (typeof obj?.message === 'string' && obj.message) return obj.message
  return e instanceof Error ? e.message : String(e)
}
