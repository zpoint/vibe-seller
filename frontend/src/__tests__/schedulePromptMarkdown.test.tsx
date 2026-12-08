/**
 * A schedule's instruction is markdown (a drafted one has headings,
 * lists and tables): the detail view renders it, never shows the raw
 * `##` / `**` / `|` source as one run-on paragraph.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { ScheduleDetailView } from '../components/ScheduleDetailView'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule } from '../test/factories'

const PROMPT = [
  '## 一、范围',
  '',
  '逐站点各查各的，**可售库存低于 20 件**的 SKU 全部列出。',
  '',
  '1. 首选：报表中心',
  '2. 备用：库存页',
  '',
  '| 平台 | 站点 |',
  '|---|---|',
  '| amazon | SA |',
].join('\n')

describe('schedule detail: the instruction', () => {
  it('renders its markdown', () => {
    const fn = vi.fn()
    render(
      <I18nextProvider i18n={i18nTestInstance}>
        <ScheduleDetailView
          schedule={makeSchedule({ title: 'Low stock', description: PROMPT })}
          scheduleTasks={[]}
          stores={[]}
          selectedStore={null}
          showAllTasks
          hasProgressingScheduleTask={false}
          selectTask={fn}
          toggleSchedulePause={fn}
          triggerSchedule={fn}
          replanSchedule={fn}
          setEditingSchedule={fn}
          deleteSchedule={fn}
          getScheduleBadge={() => ''}
          formatDate={s => s}
        />
      </I18nextProvider>,
    )
    const box = screen.getByTestId('prompt-markdown')
    expect(box.querySelector('h2')?.textContent).toBe('一、范围')
    expect(box.querySelector('strong')?.textContent).toBe('可售库存低于 20 件')
    expect(box.querySelectorAll('ol li')).toHaveLength(2)
    expect(box.querySelector('table')).not.toBeNull()
    expect(box.textContent).not.toContain('##')
  })
})
