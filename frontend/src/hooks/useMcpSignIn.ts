import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api'
import { LONG_TIMEOUT_MS } from '../lib/requestDeadline'

const BASE = '/api/custom-mcp-servers'
const POLL_MS = 1500

/** What to sign in to: a pasted server not saved yet, or a saved one. */
export type McpSignInTarget =
  | { label: string; config: string; name: string | null; replace: boolean }
  | { label: string; id: string }

export interface McpSignInResult {
  status: 'pending' | 'done' | 'failed'
  reason?: string | null
  error?: string | null
  name?: string | null
  test?: unknown
}

/** Vendors send the browser back to this computer only, so signing in
 *  works just where Vibe Seller itself runs. */
export function canSignInHere(hostname = window.location.hostname): boolean {
  return ['localhost', '127.0.0.1', '[::1]'].includes(hostname)
}

/**
 * One browser sign-in to a custom MCP server: `target` waits for the
 * click (`ask`) or for the person on the vendor's page (`waiting`).
 * `open()` must run inside a click — the tab is opened before the
 * request, or the browser blocks it as a pop-up.
 */
export function useMcpSignIn(
  onEnd: (result: McpSignInResult, target: McpSignInTarget) => void,
  onError: (e: unknown, target: McpSignInTarget) => void,
) {
  const { i18n } = useTranslation()
  const [target, setTarget] = useState<McpSignInTarget | null>(null)
  const [flow, setFlow] = useState<{ id: string; url: string } | null>(null)
  const [waiting, setWaiting] = useState(false)
  const seq = useRef(0)
  const end = useRef(onEnd)
  useEffect(() => { end.current = onEnd }, [onEnd])

  const cancel = useCallback(() => {
    seq.current += 1
    setTarget(null)
    setFlow(null)
    setWaiting(false)
  }, [])

  const ask = useCallback((next: McpSignInTarget) => {
    seq.current += 1
    setFlow(null)
    setWaiting(false)
    setTarget(next)
  }, [])

  const open = async (to: McpSignInTarget) => {
    const mine = ++seq.current
    const tab = window.open('about:blank', '_blank')
    if (tab) tab.opener = null
    setTarget(to)
    setFlow(null)
    setWaiting(true)
    // The page the browser ends on speaks the UI's language.
    const lang = `?lang=${encodeURIComponent(i18n.language || 'en')}`
    try {
      const started: { flow_id: string; url: string } = 'id' in to
        ? await api.post(`${BASE}/${to.id}/sign-in${lang}`, undefined, { timeoutMs: LONG_TIMEOUT_MS })
        : await api.post(
            `${BASE}/sign-in${lang}`,
            { config: to.config, name: to.name, replace: to.replace },
            { timeoutMs: LONG_TIMEOUT_MS },
          )
      if (mine !== seq.current) {
        tab?.close()
        return
      }
      if (tab) tab.location.href = started.url
      setFlow({ id: started.flow_id, url: started.url })
    } catch (e) {
      tab?.close()
      if (mine !== seq.current) return
      setTarget(null)
      onError(e, to)
    }
  }

  useEffect(() => {
    if (!flow || !target) return
    let stopped = false
    const timer = setInterval(async () => {
      try {
        const now: McpSignInResult = await api.get(`${BASE}/sign-in/${flow.id}`)
        if (stopped || now.status === 'pending') return
        stopped = true
        setTarget(null)
        setFlow(null)
        end.current(now, target)
      } catch { /* asked again in a moment */ }
    }, POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [flow, target])

  return { target, flow, waiting, ask, open, cancel }
}
