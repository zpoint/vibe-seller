import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
const sendEvent = vi.fn()
vi.mock('../api', () => ({ api: { get: (...a: unknown[]) => get(...a) } }))
vi.mock('../lib/telemetry', () => ({ sendEvent: (...a: unknown[]) => sendEvent(...a) }))

import { isBrowsing, useSurveyMoment } from '../hooks/useSurveyMoment'

describe('isBrowsing', () => {
  it('is browsing on a page with no task open', () => {
    expect(isBrowsing('tasks', null)).toBe(true)
    expect(isBrowsing('workspace', null)).toBe(true)
    expect(isBrowsing('settings', 'x')).toBe(true)
  })
  it('is not browsing while a task is open', () => {
    expect(isBrowsing('tasks', 'task-1')).toBe(false)
  })
})

describe('useSurveyMoment', () => {
  beforeEach(() => {
    get.mockReset()
    sendEvent.mockReset()
  })

  it('marks the moment when none of my tasks is in progress', async () => {
    get.mockResolvedValue({ count: 0 })
    renderHook(() => useSurveyMoment(true, 'workspace', null))
    await waitFor(() => expect(sendEvent).toHaveBeenCalledWith('survey_eligible', { view: 'workspace' }))
    expect(get).toHaveBeenCalledWith('/api/tasks/mine/active')
  })

  it('stays quiet while one of my tasks runs', async () => {
    get.mockResolvedValue({ count: 1 })
    renderHook(() => useSurveyMoment(true, 'settings', null))
    await waitFor(() => expect(get).toHaveBeenCalled())
    expect(sendEvent).not.toHaveBeenCalled()
  })

  it('stays quiet with a task result open, and asks nothing', () => {
    renderHook(() => useSurveyMoment(true, 'tasks', 'task-1'))
    expect(get).not.toHaveBeenCalled()
    expect(sendEvent).not.toHaveBeenCalled()
  })

  it('asks once per page, not on every render', async () => {
    get.mockResolvedValue({ count: 0 })
    const { rerender } = renderHook(({ v }) => useSurveyMoment(true, v, null), {
      initialProps: { v: 'workspace' as const },
    })
    rerender({ v: 'workspace' as const })
    await waitFor(() => expect(sendEvent).toHaveBeenCalledTimes(1))
  })

  it('does nothing before sign-in', () => {
    renderHook(() => useSurveyMoment(false, 'workspace', null))
    expect(get).not.toHaveBeenCalled()
  })
})
