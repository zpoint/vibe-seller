import type { Schedule } from '../types'

type Translate = (key: string) => string

/** The built-in knowledge-catalog schedule (app/models/schedule_constants.py). */
export const SYSTEM_CATALOG_ID = '_catalog_sync'

function isCatalog(s: Pick<Schedule, 'id' | 'is_system'>): boolean {
  return !!s.is_system && s.id === SYSTEM_CATALOG_ID
}

/** A schedule's name as shown: the built-in one in the user's language,
 *  any other as its owner wrote it. */
export function scheduleTitle(s: Pick<Schedule, 'id' | 'is_system' | 'title'>, t: Translate): string {
  return isCatalog(s) ? t('schedules.systemCatalog.title') : s.title
}

/** What the built-in schedule does, in the user's language; null for
 *  any other schedule (its instruction is shown as written). */
export function systemScheduleDescription(s: Pick<Schedule, 'id' | 'is_system'>, t: Translate): string | null {
  return isCatalog(s) ? t('schedules.systemCatalog.description') : null
}
