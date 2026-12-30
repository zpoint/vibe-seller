import type { Schedule } from '../types'

type Translate = (key: string) => string

/** The built-in knowledge-catalog schedule (app/models/schedule_constants.py). */
export const SYSTEM_CATALOG_ID = '_catalog_sync'
/** The ads workspace's built-in schedule (app/ads_plan_schedule.py). */
export const SYSTEM_ADS_WORKSPACE_ID = '_ads_plans'

/** The i18n group of a built-in schedule, or null for any other. */
function builtIn(s: Pick<Schedule, 'id' | 'is_system'>): string | null {
  if (!s.is_system) return null
  if (s.id === SYSTEM_CATALOG_ID) return 'schedules.systemCatalog'
  if (s.id === SYSTEM_ADS_WORKSPACE_ID) return 'schedules.systemAdsWorkspace'
  return null
}

/** A schedule's name as shown: a built-in one in the user's language,
 *  any other as its owner wrote it. */
export function scheduleTitle(s: Pick<Schedule, 'id' | 'is_system' | 'title'>, t: Translate): string {
  const key = builtIn(s)
  return key ? t(`${key}.title`) : s.title
}

/** What a built-in schedule does, in the user's language; null for
 *  any other schedule (its instruction is shown as written). */
export function systemScheduleDescription(s: Pick<Schedule, 'id' | 'is_system'>, t: Translate): string | null {
  const key = builtIn(s)
  return key ? t(`${key}.description`) : null
}

/** The status badge's words: the ads workspace's schedule is "disabled"
 *  while the workspace is off (it follows the workspace, never paused by
 *  hand); any other schedule is active or paused. */
export function scheduleStatusKey(s: Pick<Schedule, 'id' | 'is_system' | 'is_active'>): string {
  if (s.is_active) return 'schedules.active'
  return builtIn(s) === 'schedules.systemAdsWorkspace'
    ? 'schedules.systemAdsWorkspace.disabled'
    : 'schedules.paused'
}
