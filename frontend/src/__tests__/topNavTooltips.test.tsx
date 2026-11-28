import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import i18n from '../i18n'
import { bootApp } from '../test/appHarness'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

async function bootTopNav() {
  window.history.pushState({}, '', '/tasks')
  return bootApp({
    guideSeen: true,
    route: url => url === '/api/auth/status' ? { auth_required: true } : undefined,
  })
}

describe('top navigation tooltips', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en')
    localStorage.setItem('vibe-seller-language', 'en')
    vi.unstubAllGlobals()
  })

  it('puts language first and shows every action tooltip during keyboard navigation', async () => {
    await bootTopNav()
    const user = userEvent.setup()
    const actions: { role: 'button' | 'link'; name: string; tooltip: string }[] = [
      { role: 'button', name: '中文', tooltip: 'Language' },
      { role: 'link', name: 'Tasks guide', tooltip: 'Tasks guide' },
      { role: 'button', name: 'Contact us', tooltip: 'Contact us' },
      { role: 'button', name: 'Settings', tooltip: 'Settings' },
      { role: 'button', name: 'Sign Out', tooltip: 'Sign Out' },
    ]

    for (const action of actions) {
      await user.tab()
      const control = screen.getByRole(action.role, { name: action.name })
      expect(control).toHaveFocus()
      expect(screen.getByRole('tooltip')).toHaveTextContent(action.tooltip)
      // The visible description must not create a second control with the
      // same accessible name (notably Contact us, which also has sr-only text).
      expect(screen.getAllByRole(action.role, { name: action.name })).toHaveLength(1)
    }

    await user.tab()
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  })

  it('shows localized styled text on hover for the whole action group', async () => {
    await i18n.changeLanguage('zh')
    await bootTopNav()
    const user = userEvent.setup()
    const actions: { role: 'button' | 'link'; name: string; tooltip: string }[] = [
      { role: 'button', name: 'EN', tooltip: '语言' },
      { role: 'link', name: '任务指南', tooltip: '任务指南' },
      { role: 'button', name: '意见反馈', tooltip: '意见反馈' },
      { role: 'button', name: '设置', tooltip: '设置' },
      { role: 'button', name: '退出登录', tooltip: '退出登录' },
    ]

    for (const action of actions) {
      const control = screen.getByRole(action.role, { name: action.name })
      await user.hover(control)
      const tooltip = screen.getByRole('tooltip')
      expect(tooltip).toHaveTextContent(action.tooltip)
      expect(tooltip).toHaveClass('bg-gray-900', 'text-white', 'opacity-100')
      expect(control).toHaveAttribute('aria-describedby', tooltip.id)
      expect(screen.getAllByRole(action.role, { name: action.name })).toHaveLength(1)
      await user.unhover(control)
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    }
  })
})
