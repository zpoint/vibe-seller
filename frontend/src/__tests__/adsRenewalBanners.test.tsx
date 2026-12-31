/**
 * Renewing a store's Amazon Ads authorization, where it is asked for:
 * the bar at the top of the app (first of everything, admins only) and
 * the note under an ad task's title (worded for whoever reads it, gone
 * once the store is renewed).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'
import type { AdsAttention } from '../hooks/useAdsAttention'

const state = vi.hoisted(() => ({
  ads: { admin: true, items: [] } as AdsAttention,
  tasks: [] as unknown[],
}))
vi.mock('../hooks/useAdsAttention', () => ({ useAdsAttention: () => state.ads }))
vi.mock('../hooks/useTaskAttention', () => ({ useTaskAttention: () => state.tasks }))
vi.mock('../hooks/useScheduleAttention', () => ({
  useScheduleAttention: () => ({ approvals: [], questions: [] }),
}))
vi.mock('../hooks/useIntegrationAttention', () => ({
  useIntegrationAttention: () => [],
  useMcpAttention: () => [],
}))

import { AttentionBanner } from '../components/AttentionBanner'
import { AdsAuthTaskNote } from '../components/AdsAuthTaskNote'
import { NoticeBanner } from '../components/conversation/NoticeBanner'

const tr = i18n.createInstance()
tr.use(initReactI18next).init({
  resources: { en: { translation: enTranslation } },
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
})

const expiring = (id: string, name: string, days: number) => ({
  store_id: id, name, state: 'expiring' as const, days_left: days,
  expires_at: '2027-01-22T00:00:00+00:00',
})
const lapsed = (id: string, name: string, reason: 'expired' | 'revoked') => ({
  store_id: id, name, state: reason, days_left: 0,
  expires_at: '2026-11-30T00:00:00+00:00',
})

function bar(onOpenAdsRenewal = vi.fn()) {
  render(
    <I18nextProvider i18n={tr}>
      <AttentionBanner
        schedules={[]}
        onOpenTask={vi.fn()}
        onOpenQuestion={vi.fn()}
        onOpenApproval={vi.fn()}
        onOpenIntegrations={vi.fn()}
        onOpenCustomMcp={vi.fn()}
        onOpenAdsRenewal={onOpenAdsRenewal}
      />
    </I18nextProvider>,
  )
  return onOpenAdsRenewal
}

describe('the top bar', () => {
  beforeEach(() => {
    state.ads = { admin: true, items: [] }
    state.tasks = []
  })

  it('names the store and the days left, and opens its renewal', () => {
    state.ads.items = [expiring('s1', 'Shop A', 45)]
    const open = bar()
    const banner = screen.getByTestId('ads-renewal-banner')
    expect(banner.textContent).toContain(
      "Shop A's Ads API authorization expires in 45 days — please re-authorize",
    )
    fireEvent.click(banner)
    expect(open).toHaveBeenCalledWith('s1')
  })

  it('comes before a task waiting for a reply', () => {
    state.ads.items = [expiring('s1', 'Shop A', 45)]
    state.tasks = [{ task_id: 't1', title: 'T', store_id: null, kind: 'question', since: '', deadline: null }]
    bar()
    expect(screen.getByTestId('ads-renewal-banner')).toBeTruthy()
    expect(screen.queryByTestId('waiting-task-banner')).toBeNull()
  })

  it('says a lapsed store before one that is ending, and opens it', () => {
    state.ads.items = [lapsed('s2', 'Shop B', 'expired'), expiring('s1', 'Shop A', 10)]
    const open = bar()
    const banner = screen.getByTestId('ads-renewal-banner')
    expect(banner.textContent).toContain("Shop B's Ads API authorization has expired")
    fireEvent.click(banner)
    expect(open).toHaveBeenCalledWith('s2')
  })

  it('counts several stores and opens the most urgent', () => {
    state.ads.items = [expiring('s1', 'Shop A', 10), expiring('s3', 'Shop C', 40)]
    const open = bar()
    const banner = screen.getByTestId('ads-renewal-banner')
    expect(banner.textContent).toContain("2 stores' Ads API authorizations expire soon")
    fireEvent.click(banner)
    expect(open).toHaveBeenCalledWith('s1')
  })

  it('says a revoked store is no longer valid', () => {
    state.ads.items = [lapsed('s2', 'Shop B', 'revoked')]
    bar()
    expect(screen.getByTestId('ads-renewal-banner').textContent).toContain(
      "Shop B's Ads API authorization is no longer valid — its ads go through the browser until you re-authorize",
    )
  })

  it('is not shown to someone who cannot renew', () => {
    state.ads = { admin: false, items: [expiring('s1', 'Shop A', 45)] }
    bar()
    expect(screen.queryByTestId('ads-renewal-banner')).toBeNull()
  })
})

function note(onOpenSettings = vi.fn()) {
  render(
    <I18nextProvider i18n={tr}>
      <AdsAuthTaskNote storeId="s1" onOpenSettings={onOpenSettings} />
    </I18nextProvider>,
  )
  return onOpenSettings
}

describe('the note on an ad task', () => {
  beforeEach(() => {
    state.ads = { admin: true, items: [] }
  })

  it('tells an admin the days left and opens the store in Settings', () => {
    state.ads.items = [expiring('s1', 'Shop A', 45)]
    const open = note()
    expect(screen.getByTestId('ads-auth-task-note').textContent).toContain(
      "Shop A's Ads API authorization expires in 45 days. Please re-authorize.",
    )
    fireEvent.click(screen.getByTestId('ads-auth-task-note-renew'))
    expect(open).toHaveBeenCalledWith('integrations', 'ads-store-s1')
  })

  it('tells a member to ask an admin, with no button', () => {
    state.ads = { admin: false, items: [expiring('s1', 'Shop A', 45)] }
    note()
    expect(screen.getByTestId('ads-auth-task-note').textContent).toContain(
      'Ask an admin to re-authorize.',
    )
    expect(screen.queryByTestId('ads-auth-task-note-renew')).toBeNull()
  })

  it('says an expired store needs re-authorizing', () => {
    state.ads.items = [lapsed('s1', 'Shop A', 'expired')]
    note()
    expect(screen.getByTestId('ads-auth-task-note').textContent).toContain(
      "This store's Amazon Ads API authorization has expired. Please re-authorize.",
    )
  })

  it('says a revoked store needs re-authorizing, with the way to do it', () => {
    state.ads.items = [lapsed('s1', 'Shop A', 'revoked')]
    const open = note()
    expect(screen.getByTestId('ads-auth-task-note').textContent).toContain(
      "This store's Amazon Ads API authorization is no longer valid. Please re-authorize.",
    )
    fireEvent.click(screen.getByTestId('ads-auth-task-note-renew'))
    expect(open).toHaveBeenCalledWith('integrations', 'ads-store-s1')
  })

  it('is gone once the store is renewed', () => {
    state.ads.items = []
    note()
    expect(screen.queryByTestId('ads-auth-task-note')).toBeNull()
  })

  it('says an authorization removed mid-task went to the browser, in each language', async () => {
    state.ads.items = []
    const open = vi.fn()
    const { unmount } = render(
      <I18nextProvider i18n={tr}>
        <AdsAuthTaskNote storeId="s1" removed onOpenSettings={open} />
      </I18nextProvider>,
    )
    const shown = screen.getByTestId('ads-auth-task-note')
    expect(shown.dataset.state).toBe('removed')
    expect(shown.textContent).toContain(
      "This store's Amazon Ads API authorization was removed, so its ads now go through the browser. Re-authorize it to use the API again.",
    )
    fireEvent.click(screen.getByTestId('ads-auth-task-note-renew'))
    expect(open).toHaveBeenCalledWith('integrations', 'ads-store-s1')
    unmount()

    const zh = i18n.createInstance()
    await zh.use(initReactI18next).init({
      resources: { zh: { translation: zhTranslation } },
      lng: 'zh',
      interpolation: { escapeValue: false },
    })
    render(
      <I18nextProvider i18n={zh}>
        <AdsAuthTaskNote storeId="s1" removed />
      </I18nextProvider>,
    )
    expect(screen.getByTestId('ads-auth-task-note').textContent).toContain(
      '该店铺的亚马逊 Ads API 授权已取消，广告将改用浏览器操作。如需继续使用 API，请重新授权。',
    )
  })

  it('a lapsed store on the bar is worded as the bar says, removed or not', () => {
    state.ads.items = [lapsed('s1', 'Shop A', 'revoked')]
    render(
      <I18nextProvider i18n={tr}>
        <AdsAuthTaskNote storeId="s1" removed />
      </I18nextProvider>,
    )
    expect(screen.getByTestId('ads-auth-task-note').dataset.state).toBe('revoked')
  })

  it('is not repeated in the conversation', () => {
    const { container } = render(
      <I18nextProvider i18n={tr}>
        <NoticeBanner notice={{ kind: 'ads_auth', store_id: 's1' }} />
      </I18nextProvider>,
    )
    expect(container.textContent).toBe('')
  })
})
