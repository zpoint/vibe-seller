/**
 * The ad-apply assistant row (app/routers/tasks_ad_declaration.py
 * `_with_approval`): a machine marker on the first line, agent-readable
 * English below it. The UI words the heading in the user's language and
 * lists the frozen rows; the agent's rebuilt history keeps the plain
 * text, so which changes were approved keeps being stated to it.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import i18n from '../i18n'
import { NoticeBanner } from '../components/conversation/NoticeBanner'
import { parseAdApply } from '../lib/adApply'
import { buildConversationItems } from '../lib/conversation'
import type { Task } from '../types'

const ROW = [
  '<!--vibe:ad-apply confirmed-->',
  'Applying the approved ad changes:',
  '- A1234567 / widget (exact): raise 1.00 -> 1.35',
].join('\n')

describe('parseAdApply', () => {
  it('reads the marker, the flag and the rows', () => {
    expect(parseAdApply(ROW)).toEqual({
      kind: 'ad_apply',
      confirmed: true,
      changes: ['A1234567 / widget (exact): raise 1.00 -> 1.35'],
    })
  })

  it('reads the unconfirmed flag and an empty approval', () => {
    expect(
      parseAdApply(
        [
          '<!--vibe:ad-apply unconfirmed-->',
          'Applying ad changes the user has NOT confirmed:',
          '- (none)',
        ].join('\n'),
      ),
    ).toEqual({ kind: 'ad_apply', confirmed: false, changes: [] })
  })

  it('leaves a plain agent message alone', () => {
    expect(parseAdApply('Applying the approved ad changes:\n- x')).toBeNull()
    expect(parseAdApply('half a marker <!--vibe:ad-apply confirmed-->')).toBeNull()
  })
})

const task = (over: Partial<Task> = {}): Task =>
  ({ id: 't1', status: 'running', plan_mode: false, ...over }) as Task

describe('the ad-apply row in the conversation', () => {
  it('rebuilds as a notice, not an English agent bubble', () => {
    const items = buildConversationItems(
      [
        { role: 'user', content: 'go ahead' },
        { role: 'assistant', content: ROW },
        { role: 'assistant', content: 'plain narration' },
      ],
      task(),
    )
    expect(items.map(i => i.type)).toEqual([
      'user_message',
      'notice',
      'agent_message',
    ])
    expect(items[1].notice?.kind).toBe('ad_apply')
    expect(items[1].notice?.confirmed).toBe(true)
    expect(items[1].notice?.changes).toEqual([
      'A1234567 / widget (exact): raise 1.00 -> 1.35',
    ])
  })
})

describe('the ad-apply notice language', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('words the heading and lists the rows in Chinese', async () => {
    await i18n.changeLanguage('zh')
    render(
      <I18nextProvider i18n={i18n}>
        <NoticeBanner notice={parseAdApply(ROW)!} />
      </I18nextProvider>,
    )
    const banner = screen.getByTestId('notice-ad-apply')
    expect(banner).toHaveTextContent('正在应用已确认的广告调整：')
    expect(banner).toHaveTextContent('A1234567 / widget (exact): raise 1.00 -> 1.35')
    expect(banner.textContent).not.toContain('Applying')
  })

  it('words an unconfirmed, empty approval in English', async () => {
    await i18n.changeLanguage('en')
    render(
      <I18nextProvider i18n={i18n}>
        <NoticeBanner
          notice={parseAdApply(
            '<!--vibe:ad-apply unconfirmed-->\n' +
              'Applying ad changes the user has NOT confirmed:\n- (none)',
          )!}
        />
      </I18nextProvider>,
    )
    const banner = screen.getByTestId('notice-ad-apply')
    expect(banner).toHaveTextContent(
      'Applying ad changes you have NOT confirmed:',
    )
    expect(banner).toHaveTextContent('(none)')
  })
})
