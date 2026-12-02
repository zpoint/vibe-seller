/**
 * The private-path notice names the vendor in the UI's language — the
 * backend sends both display names (app/ai/output_tripwire.py), the
 * banner picks one. Uses the app's own i18n (en + zh), not the
 * English-only conversation test instance.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import i18n from '../i18n'
import { NoticeBanner } from '../components/conversation/NoticeBanner'

const notice = {
  kind: 'private_path_output',
  source: 'vendor' as const,
  vendor_name_en: 'BitBrowser',
  vendor_name_zh: '比特浏览器',
}

function renderBanner() {
  return render(
    <I18nextProvider i18n={i18n}>
      <NoticeBanner notice={notice} />
    </I18nextProvider>,
  )
}

describe('private-path notice language', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('names the vendor in Chinese, once', async () => {
    await i18n.changeLanguage('zh')
    renderBanner()
    const text = screen.getByTestId('notice-private-path').textContent || ''
    expect(text).toContain('比特浏览器的私有文件路径')
    expect(text).not.toContain('浏览器浏览器')
    expect(text).toContain('任务没有停止')
  })

  it('names the vendor in English', async () => {
    await i18n.changeLanguage('en')
    renderBanner()
    expect(screen.getByTestId('notice-private-path')).toHaveTextContent(
      'private file path of BitBrowser',
    )
  })
})
