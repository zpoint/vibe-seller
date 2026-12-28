/** Fired (from the server's SSE) when a saved app setting changed, so
 *  every open page re-reads what that setting gates instead of acting
 *  on a stale value. `detail` is the server event: the setting key and
 *  its saved string value (the same shape PUT /api/settings stores). */
export const SETTINGS_CHANGED_EVENT = 'vibe:settings-changed'

export interface SettingsChangedDetail {
  key: string
  value: string
}
