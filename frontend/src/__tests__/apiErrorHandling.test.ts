import { describe, it, expect, vi, beforeEach } from 'vitest'
import { api, storeCreateError, storeErrorMessage } from '../api'

const mockFetch = vi.fn()
global.fetch = mockFetch

beforeEach(() => {
  mockFetch.mockClear()
})

describe('api error handling', () => {
  describe('api.put', () => {
    it('throws on 409 with detail message', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 409,
        json: () =>
          Promise.resolve({
            detail:
              'Cannot rename store with active browser session. Stop the browser first.',
          }),
      })

      await expect(api.put('/api/stores/123', { name: 'New' })).rejects.toThrow(
        'Cannot rename store with active browser session'
      )
    })

    it('throws on 400 with detail message', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 400,
        json: () => Promise.resolve({ detail: 'Username already in use' }),
      })

      await expect(
        api.put('/api/users/123', { username: 'taken' })
      ).rejects.toThrow('Username already in use')
    })

    it('throws generic message when no detail', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: () => Promise.reject(new Error('not json')),
      })

      await expect(api.put('/api/test', {})).rejects.toThrow(
        'Request failed (500)'
      )
    })

    it('returns data on success', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ ok: true }),
      })

      const result = await api.put('/api/test', { x: 1 })
      expect(result).toEqual({ ok: true })
    })
  })

  describe('api.del', () => {
    it('throws on 400 with detail message', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 400,
        json: () => Promise.resolve({ detail: 'Cannot delete yourself' }),
      })

      await expect(api.del('/api/users/123')).rejects.toThrow(
        'Cannot delete yourself'
      )
    })

    it('throws on 409 with detail message', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 409,
        json: () =>
          Promise.resolve({ detail: 'Cannot delete store with active tasks' }),
      })

      await expect(api.del('/api/stores/123')).rejects.toThrow(
        'Cannot delete store with active tasks'
      )
    })

    it('returns data on success', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ ok: true }),
      })

      const result = await api.del('/api/test')
      expect(result).toEqual({ ok: true })
    })
  })

  describe('api.put throws 401 as unauthorized', () => {
    it('throws unauthorized on 401', async () => {
      mockFetch.mockResolvedValueOnce({ ok: false, status: 401 })

      await expect(api.put('/api/test', {})).rejects.toThrow('unauthorized')
    })
  })

  describe('api.del throws 401 as unauthorized', () => {
    it('throws unauthorized on 401', async () => {
      mockFetch.mockResolvedValueOnce({ ok: false, status: 401 })

      await expect(api.del('/api/test')).rejects.toThrow('unauthorized')
    })
  })
})

describe('storeCreateError', () => {
  // Echoing fake t: returns the key, with interpolation vars appended so a
  // test can tell the two branches (and their args) apart.
  const t = (key: string, opts?: Record<string, unknown>) =>
    opts ? `${key}:${JSON.stringify(opts)}` : key

  it('passes through an ordinary plain-text server error', () => {
    const e = Object.assign(new Error('Store creation failed'), {
      status: 409,
      detail: 'Store creation failed',
    })
    expect(storeCreateError(e, t)).toBe(
      'settings.createStoreFailed:{"msg":"Store creation failed"}',
    )
  })

  it('translates a typed store-name collision with its existing localized copy', () => {
    const e = Object.assign(new Error('Request failed (409)'), {
      status: 409,
      detail: {
        code: 'store_name_collision', store_name: 'Existing <Store>',
        slug: 'existing', message: 'English API fallback',
      },
    })
    expect(storeCreateError(e, t)).toBe(
      `settings.createStoreFailed:${JSON.stringify({
        msg: `settings.storeNameCollision:${JSON.stringify({
          name: 'Existing <Store>', slug: 'existing',
        })}`,
      })}`,
    )
    // The rename form uses the unwrapped helper for the same backend code.
    expect(storeErrorMessage(e, t)).toBe(
      `settings.storeNameCollision:${JSON.stringify({
        name: 'Existing <Store>', slug: 'existing',
      })}`,
    )
  })

  it('shows the backend detail for a non-409 error too', () => {
    const e = Object.assign(new Error('boom'), { status: 500 })
    expect(storeCreateError(e, t)).toBe('settings.createStoreFailed:{"msg":"boom"}')
  })

  it('translates a duplicate binding and interpolates the existing store name', () => {
    const name = `Existing <Store> & "A"`
    const e = Object.assign(new Error('Request failed (409)'), {
      status: 409,
      detail: {
        code: 'browser_profile_already_bound',
        store_name: name,
        message: 'English API fallback',
      },
    })
    expect(storeCreateError(e, t)).toBe(
      `settings.createStoreFailed:${JSON.stringify({
        msg: `settings.browserProfileAlreadyBound:${JSON.stringify({ name })}`,
      })}`,
    )
  })

  it('translates the structured account_changed race', () => {
    const e = Object.assign(new Error('Request failed (409)'), {
      status: 409,
      detail: { code: 'account_changed', message: 'English API fallback' },
    })
    expect(storeCreateError(e, t)).toBe(
      'settings.createStoreFailed:{"msg":"settings.storeAccountChanged"}',
    )
  })

  it('tolerates a non-Error / missing message', () => {
    expect(storeCreateError({}, t)).toBe('settings.createStoreFailed:{"msg":""}')
  })
})
