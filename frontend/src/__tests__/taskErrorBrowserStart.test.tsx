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
  '[NEEDS_HUMAN_LOGIN] Ziniao account login asks for a verification step that ' +
  'automation cannot pass (statusCode -10003): 当前登录的账号要求进行二步验证'

function renderNote(lng: 'en' | 'zh', props: Partial<Parameters<typeof TaskErrorNote>[0]>) {
  return render(
    <I18nextProvider i18n={i18nFor(lng)}>
      <TaskErrorNote error={NEEDS_LOGIN} category="needs_human_login" {...props} />
    </I18nextProvider>,
  )
}

/** A registry vendor WITH its own text namespace: the card is the
 *  same, only the client's name changes. */
const prefixedVendor: BrowserVendor = {
  ...launchVendor,
  key: 'acmebrowser',
  display_name_en: 'Acme Browser',
  display_name_zh: 'Acme 浏览器',
  picker_kind: 'generic',
  i18n_prefix: 'vendors.acmebrowser.',
}

describe('browser-start failure card', () => {
  it('zh: title, store and client, the short step, the docs link', () => {
    renderNote('zh', { vendor: launchVendor, storeName: 'acme' })
    const card = screen.getByTestId('task-error')
    expect(card.getAttribute('data-kind')).toBe('needs_human_login')
    expect(card.textContent).toContain('紫鸟账号登录要求二步验证')
    expect(card.textContent).toContain('店铺：acme · 浏览器：紫鸟 · AI 已停下')
    expect(card.textContent).toContain(
      '请让紫鸟主账号在管理后台关闭这个账号的登录二步验证，然后点「重试」。',
    )
    expect(card.textContent).not.toContain('NEEDS_HUMAN_LOGIN')
    const link = card.querySelector('a[href*="docs.vibe-sellers.com"]')
    expect(link?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/ziniao/#ziniao-two-step-verification',
    )
  })

  it('en: the same card in English', () => {
    renderNote('en', { vendor: launchVendor, storeName: 'acme' })
    const card = screen.getByTestId('task-error')
    expect(card.textContent).toContain("The Ziniao account's login asks for two-step verification")
    expect(card.textContent).toContain('Store: acme · Browser: Ziniao')
    expect(card.textContent).toContain(
      "Have the Ziniao main account turn off this account's login two-step verification in its admin console, then click Retry.",
    )
    expect(card.querySelector('a')?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/en/ziniao/#ziniao-two-step-verification',
    )
  })

  it('another backend renders the same card with its own name', () => {
    renderNote('zh', { vendor: prefixedVendor, storeName: 'acme' })
    const card = screen.getByTestId('task-error')
    expect(card.getAttribute('data-kind')).toBe('needs_human_login')
    expect(card.textContent).toContain('Acme 浏览器账号登录要求二步验证')
    expect(card.textContent).toContain('请让Acme 浏览器主账号在管理后台关闭')
  })

  it('without a known vendor it names a generic client', () => {
    renderNote('zh', { storeName: 'acme' })
    expect(screen.getByTestId('task-error').textContent).toContain(
      '浏览器客户端账号登录要求二步验证',
    )
  })

  it('any other start failure: cause unknown, the client reply quoted, real-cases docs', () => {
    renderNote('zh', {
      vendor: launchVendor,
      storeName: 'acme',
      category: 'browser_start_failed',
      error: '[BROWSER_START_FAILED] Failed to start browser: 此账号未开通 WebDriver 权限。',
    })
    const card = screen.getByTestId('task-error')
    expect(card.getAttribute('data-kind')).toBe('browser_start_failed')
    const text = card.textContent ?? ''
    expect(text).toContain('店铺浏览器没能启动，原因未知')
    expect(text).toContain('紫鸟返回：「Failed to start browser: 此账号未开通 WebDriver 权限。」')
    expect(text).toContain('请按「查看解决办法」里的常见情况检查后点「重试」。')
    expect(text).not.toContain('[BROWSER_START_FAILED]')
    expect(card.querySelector('a')?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/browsers/#error-browser-start-failed',
    )
  })

  it('a start call with no answer: the same cause-unknown card (en)', () => {
    renderNote('en', {
      vendor: launchVendor,
      storeName: 'acme',
      category: 'browser_start_failed',
      error: '[BROWSER_START_FAILED] The browser start call got no answer (HTTP 000).',
    })
    const card = screen.getByTestId('task-error')
    expect(card.textContent).toContain('The store browser could not be started; cause unknown')
    expect(card.textContent).toContain('Ziniao replied: "The browser start call got no answer (HTTP 000)."')
    expect(card.querySelector('a')?.getAttribute('href')).toBe(
      'https://docs.vibe-sellers.com/en/browsers/#error-browser-start-failed',
    )
  })

  it('a taxonomy code with its own fix keeps its banner sentence', () => {
    renderNote('zh', { category: 'unsupported_kernel', error: '[UNSUPPORTED_KERNEL] Firefox' })
    const note = screen.getByTestId('task-error')
    expect(note.getAttribute('data-kind')).toBeNull()
    expect(note.textContent).toContain('Chrome 内核')
  })

  it('a non-browser failure keeps the plain banner', () => {
    renderNote('zh', { category: 'rate_limit', error: 'rate limited' })
    expect(screen.getByTestId('task-error').getAttribute('data-kind')).toBeNull()
  })
})
