/**
 * A failed store-browser start shows ONE card for every backend: the
 * reason from the failure kind, the store and the client by name, what
 * a person does, and the docs section — never the raw error string.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'
import { TaskErrorNote } from '../components/TaskErrorNote'
import type { BrowserVendor } from '../types'

vi.mock('../api', () => ({ api: { get: vi.fn(async () => []), post: vi.fn() } }))

function i18nFor(lng: 'en' | 'zh') {
  const inst = i18n.createInstance()
  inst.use(initReactI18next).init({
    resources: { en: { translation: enTranslation }, zh: { translation: zhTranslation } },
    lng, fallbackLng: 'en', interpolation: { escapeValue: false },
  })
  return inst
}

/** A launch-mode client with no text namespace of its own (Ziniao's
 *  shape in the registry). */
const launchVendor: BrowserVendor = {
  key: 'ziniao',
  display_name_en: 'Ziniao',
  display_name_zh: '紫鸟',
  kind: 'antidetect',
  platforms: ['windows', 'macos'],
  selectable: true,
  account_cardinality: 'multi',
  credential_fields: [],
  lists_profiles: true,
  profiles_scope: 'account',
  picker_kind: 'custom',
  i18n_prefix: '',
  docs: {},
}

const NEEDS_LOGIN =
  '[NEEDS_HUMAN_LOGIN] Ziniao account needs a person to sign in and verify ' +
  '(statusCode -10003): 当前登录的账号要求进行二步验证'

function renderNote(lng: 'en' | 'zh', props: Partial<Parameters<typeof TaskErrorNote>[0]>) {
  return render(
    <I18nextProvider i18n={i18nFor(lng)}>
      <TaskErrorNote error={NEEDS_LOGIN} category="needs_human_login" {...props} />
    </I18nextProvider>,
  )
}

describe('browser-start failure card', () => {
  it('zh: names the store and client, says what to do, links the docs', () => {
    renderNote('zh', { vendor: launchVendor, storeName: 'acme' })
    const card = screen.getByTestId('task-error')
    expect(card.textContent).toContain('店铺「acme」的紫鸟账号需要二次验证/重新登录')
    expect(card.textContent).toContain('打开紫鸟客户端，登录并完成验证')
    expect(card.textContent).toContain('「重试」')
    expect(card.textContent).not.toContain('NEEDS_HUMAN_LOGIN')
    const link = card.querySelector('a[href*="docs.vibe-sellers.com"]')
    expect(link?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/browsers/#error-needs-human-login',
    )
  })

  it('en: the same card in English', () => {
    renderNote('en', { vendor: launchVendor, storeName: 'acme' })
    const card = screen.getByTestId('task-error')
    expect(card.textContent).toContain('The Ziniao account for store "acme" needs verification')
    expect(card.textContent).toContain('press Retry')
    expect(card.querySelector('a')?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/en/browsers/#error-needs-human-login',
    )
  })

  it('without a known vendor it names a generic client', () => {
    renderNote('zh', { storeName: 'acme' })
    expect(screen.getByTestId('task-error').textContent).toContain(
      '店铺「acme」的浏览器客户端账号需要二次验证/重新登录',
    )
  })

  it('an untyped start failure quotes the client words, not the code', () => {
    renderNote('zh', {
      vendor: launchVendor,
      storeName: 'acme',
      category: 'browser_start_failed',
      error: '[BROWSER_START_FAILED] Failed to start browser: 未开通WebDriver权限',
    })
    const text = screen.getByTestId('task-error').textContent ?? ''
    expect(text).toContain('店铺「acme」的浏览器（紫鸟）没能启动')
    expect(text).toContain('原因：Failed to start browser: 未开通WebDriver权限')
    expect(text).not.toContain('[BROWSER_START_FAILED]')
  })
})
