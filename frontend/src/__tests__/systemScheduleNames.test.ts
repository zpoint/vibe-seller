/** The built-in schedules read in the user's language; others as written. */
import { describe, it, expect } from 'vitest'
import { scheduleStatusKey, scheduleTitle, systemScheduleDescription } from '../lib/systemSchedule'
import en from '../i18n/locales/en/translation.json'
import zh from '../i18n/locales/zh/translation.json'

const tr = (dict: Record<string, unknown>) => (key: string) =>
  key.split('.').reduce<unknown>((o, k) => (o as Record<string, unknown>)?.[k], dict) as string

describe('built-in schedule names', () => {
  it('names the ads workspace schedule after the feature', () => {
    const s = { id: '_ads_plans', is_system: true, title: 'Ads workspace schedule' }
    expect(scheduleTitle(s, tr(zh))).toBe('广告工作台定时任务')
    expect(scheduleTitle(s, tr(en))).toBe('Ads workspace schedule')
    expect(systemScheduleDescription(s, tr(zh))).toContain('每 10 分钟')
    expect(systemScheduleDescription(s, tr(zh))).toContain('广告工作台')
    // Plain words for the person, not how it works inside.
    expect(systemScheduleDescription(s, tr(zh))).not.toMatch(/模型|花钱|检查时间/)
    expect(systemScheduleDescription(s, tr(en))).not.toMatch(/model|cost/i)
    expect(JSON.stringify([en, zh])).not.toMatch(/广告执行计划|Ad execution plans/)
  })

  it('leaves a person\'s own schedule as written', () => {
    const s = { id: '_ads_plans', is_system: false, title: 'My own' }
    expect(scheduleTitle(s, tr(zh))).toBe('My own')
    expect(systemScheduleDescription(s, tr(zh))).toBeNull()
  })

  it('reads disabled, not paused, while the ads workspace is off', () => {
    const off = { id: '_ads_plans', is_system: true, is_active: false }
    expect(tr(zh)(scheduleStatusKey(off))).toBe('已禁用')
    expect(tr(en)(scheduleStatusKey(off))).toBe('Disabled')
    expect(scheduleStatusKey({ ...off, is_active: true })).toBe('schedules.active')
    expect(scheduleStatusKey({ id: 'mine', is_system: false, is_active: false }))
      .toBe('schedules.paused')
  })
})
