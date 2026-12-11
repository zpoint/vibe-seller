/** Fold state of the Knowledge sidebar.
 *
 *  Every collapsible row has a key and a default; the shared set holds
 *  only the keys the user flipped, so a row is open when its default
 *  and its membership disagree. A store that first appears after a
 *  reload therefore opens (its default) while a store the user folded
 *  stays folded across refetches. */
export const WS_FOLD = {
  skills: 'section:skills',
  officialSkills: 'section:skills:official',
  mySkills: 'section:skills:mine',
  officialKnowledge: 'section:project',
  myKnowledge: 'section:local',
  storeKnowledge: 'section:stores',
  store: (slug: string) => `store:${slug}`,
  storeData: (slug: string) => `storeData:${slug}`,
  dataFolder: (slug: string, folder: string) => `data:${slug}:${folder}`,
} as const

/** Rows open on page load; every other key starts folded. */
const OPEN_BY_DEFAULT = (key: string) =>
  key === WS_FOLD.storeKnowledge || key.startsWith('store:')

export function isWsOpen(toggles: Set<string>, key: string): boolean {
  return OPEN_BY_DEFAULT(key) !== toggles.has(key)
}
