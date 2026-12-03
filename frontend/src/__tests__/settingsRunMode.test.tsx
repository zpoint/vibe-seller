/**
 * Settings → General: the task default is the same Auto / Review switch
 * (ModeSwitch, `runMode` copy) as a task's footer and the schedule form,
 * and there is no workspace default for an all-stores schedule's mode —
 * a new one is always one task unless its Advanced box says otherwise.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { i18nTestInstance } from '../test/helpers'
import type { AuthUser } from '../types'

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))
vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(),
  optOutTelemetry: vi.fn(),
}))

import { GeneralPanel } from '../components/settings/GeneralPanel'

const user: AuthUser = {
  id: 'u1',
  username: 'admin',
  email: null,
  role: 'admin',
  is_active: true,
  avatar_url: null,
  plan_mode_default: false,
  debug_mode: false,
  default_profile_id: 'default',
  sync_profile_to_schedules: false,
  created_at: '2026-01-01T00:00:00Z',
}

beforeEach(() => {
  vi.clearAllMocks()
  mockApi.get.mockResolvedValue({ default_schedule_phase_mode: 'fanout' })
  mockApi.put.mockResolvedValue({ ok: true })
  mockApi.patch.mockResolvedValue({})
})

function renderPanel() {
  const setCurrentUser = vi.fn()
  render(
    <I18nextProvider i18n={i18nTestInstance}>
      <GeneralPanel currentUser={user} setCurrentUser={setCurrentUser} />
    </I18nextProvider>,
  )
  return setCurrentUser
}

describe('Settings → General', () => {
  it('the default execution mode is the shared switch and saves to the profile', async () => {
    renderPanel()
    expect(screen.getByText('Execution mode')).toBeTruthy()
    expect(screen.getByText('Runs automatically')).toBeTruthy()
    const auto = screen.getByRole('button', { name: 'Auto' })
    expect(auto.getAttribute('aria-pressed')).toBe('true')

    fireEvent.click(screen.getByRole('button', { name: 'Review' }))
    await waitFor(() => expect(mockApi.patch).toHaveBeenCalled())
    expect(mockApi.patch.mock.calls[0]).toEqual([
      '/api/auth/me/profile',
      { plan_mode_default: true },
    ])
  })

  it('offers no default mode for all-stores schedules', async () => {
    renderPanel()
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled())
    expect(screen.queryByRole('radio')).toBeNull()
    expect(screen.queryByText('One task for each store')).toBeNull()
  })
})
