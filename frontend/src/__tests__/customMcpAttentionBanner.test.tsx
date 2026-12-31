/**
 * The top bar for custom MCP servers whose authorization expired
 * (GET /api/custom-mcp-servers/attention): one names the server, several
 * share ONE bar with their number, and it opens Settings → Integrations.
 */
import { describe, it, expect, vi } from 'vitest'
import { act, fireEvent, screen } from '@testing-library/react'
import { bootApp } from '../test/appHarness'
import en from '../i18n/locales/en/translation.json'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

function route(mcp: unknown[], platforms: unknown[] = []) {
  return (url: string) => {
    if (url === '/api/stores' || url === '/api/schedules') return []
    if (url === '/api/schedules/attention') return { plan_approvals: [], planner_questions: [] }
    if (url === '/api/tasks/attention') return { waiting_tasks: [] }
    if (url === '/api/integrations/cli/attention') return { items: platforms }
    if (url === '/api/custom-mcp-servers/attention') return { items: mcp }
    if (url === '/api/settings') return {}
    return undefined
  }
}
const item = (key: string) => ({ key, title: `${key} ERP` })

describe('expired custom MCP servers in the top bar', () => {
  it('names the only one and opens the settings page', async () => {
    window.history.pushState({}, '', '/tasks')
    const { router } = await bootApp({ route: route([item('acme')]) })
    const bar = await screen.findByTestId('mcp-expired-banner')
    expect(bar).toHaveTextContent('acme ERP')
    await act(async () => { fireEvent.click(bar) })
    await act(async () => { await new Promise(r => setTimeout(r, 0)) })
    expect(router.state.location.pathname).toBe('/settings/integrations')
  })

  it('counts several in one bar', async () => {
    window.history.pushState({}, '', '/tasks')
    await bootApp({ route: route(['a', 'b', 'c'].map(item)) })
    expect(await screen.findByTestId('mcp-expired-banner')).toHaveTextContent(
      en.integrationBanner.mcpMany.replace('{{count}}', '3'),
    )
  })

  it('never stacks under another bar', async () => {
    window.history.pushState({}, '', '/tasks')
    await bootApp({ route: route([item('acme')], [{ key: 'wecom', title: 'WeCom' }]) })
    await screen.findByTestId('integration-expired-banner')
    expect(screen.queryByTestId('mcp-expired-banner')).toBeNull()
  })
})
