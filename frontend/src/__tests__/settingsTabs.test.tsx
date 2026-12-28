/**
 * Contract tests for the Settings tab shape after the redesign:
 *   - tabs: aiAgent, integrations, email, general, account, stores
 *   - tab_security renamed to tab_account (login settings + users)
 *   - tab_channels renamed to tab_email (email accounts)
 *   - new tab_general for cross-cutting defaults (task retention,
 *     concurrency, schedule defaults, telemetry, default plan mode)
 *   - the API-tokens tab is retired: personal API keys live as the
 *     first card inside Integrations (external agents need them)
 *   - eventSync tab still removed; its content lives in Integrations
 */
import { describe, it, expect } from 'vitest'
import fs from 'fs'
import path from 'path'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'
import { SETTINGS_TABS } from '../lib/route'

const settingsSource = fs.readFileSync(
  path.resolve(__dirname, '../views/SettingsView.tsx'),
  'utf-8',
)
const integrationsPanelSource = fs.readFileSync(
  path.resolve(
    __dirname,
    '../components/settings/IntegrationsPanel.tsx',
  ),
  'utf-8',
)
const appSource = fs.readFileSync(
  path.resolve(__dirname, '../App.tsx'),
  'utf-8',
)

type SettingsTranslations = { settings: Record<string, string> }

describe('Settings tab redesign', () => {
  describe('translations', () => {
    it('EN: new tab keys are present', () => {
      const s = (enTranslation as SettingsTranslations).settings
      expect(s.tab_stores).toBeTruthy()
      expect(s.tab_general).toBeTruthy()
      expect(s.tab_aiAgent).toBeTruthy()
      expect(s.tab_email).toBeTruthy()
      expect(s.tab_account).toBeTruthy()
      expect(s.tab_integrations).toBeTruthy()
    })

    it('ZH: new tab keys are present', () => {
      const s = (zhTranslation as SettingsTranslations).settings
      expect(s.tab_stores).toBeTruthy()
      expect(s.tab_general).toBeTruthy()
      expect(s.tab_aiAgent).toBeTruthy()
      expect(s.tab_email).toBeTruthy()
      expect(s.tab_account).toBeTruthy()
      expect(s.tab_integrations).toBeTruthy()
    })

    it('EN: legacy keys are removed', () => {
      const s = (enTranslation as SettingsTranslations).settings
      expect('tab_security' in s).toBe(false)
      expect('tab_channels' in s).toBe(false)
      expect('tab_eventSync' in s).toBe(false)
      expect('tab_apiTokens' in s).toBe(false)
    })

    it('ZH: legacy keys are removed', () => {
      const s = (zhTranslation as SettingsTranslations).settings
      expect('tab_security' in s).toBe(false)
      expect('tab_channels' in s).toBe(false)
      expect('tab_eventSync' in s).toBe(false)
      expect('tab_apiTokens' in s).toBe(false)
    })
  })

  describe('SettingsView source', () => {
    it('tab list contains new tabs and excludes legacy ones', () => {
      // The view renders the shared list (lib/route owns the order, so
      // the default tab follows it).
      expect(settingsSource).toMatch(/SETTINGS_TABS\.map\(/)
      const tabList: readonly string[] = SETTINGS_TABS
      expect(tabList).toContain('general')
      expect(tabList).toContain('account')
      expect(tabList).toContain('email')
      expect(tabList).not.toContain('apiTokens')
      expect(tabList).not.toContain('security')
      expect(tabList).not.toContain('channels')
      expect(tabList).not.toContain('eventSync')
    })

    it('does not branch on legacy tab keys', () => {
      expect(settingsSource).not.toMatch(/settingsTab\s*===\s*['"]eventSync['"]/)
      expect(settingsSource).not.toMatch(/settingsTab\s*===\s*['"]security['"]/)
      expect(settingsSource).not.toMatch(/settingsTab\s*===\s*['"]channels['"]/)
      expect(settingsSource).not.toMatch(/settingsTab\s*===\s*['"]apiTokens['"]/)
    })

    it('IntegrationsPanel orders the cards: ads, API keys, chat bots, Google Workspace, TickTick', () => {
      const at = (needle: string) => integrationsPanelSource.indexOf(needle)
      const order = [
        at('<AmazonAdsPanel'),
        at('<ApiTokensPanel'),
        at('<ChatBotSection'),
        at('<WorkplaceCliPanel isAdmin={isAdmin} google'),
        at('<Dida365Panel'),
      ]
      for (const i of order) expect(i).toBeGreaterThanOrEqual(0)
      expect([...order].sort((a, b) => a - b)).toEqual(order)
    })

    it('IntegrationsPanel still renders Dida365Panel + chat bots', () => {
      expect(integrationsPanelSource).toMatch(/<Dida365Panel\s*\/>/)
      expect(integrationsPanelSource).toMatch(
        /<ChatBotSection isAdmin=\{isAdmin\} \/>/,
      )
    })
  })

  describe('Remote Control tab', () => {
    it('is named in both languages', () => {
      expect((enTranslation as SettingsTranslations).settings.tab_remoteControl).toBe('Remote Control')
      expect((zhTranslation as SettingsTranslations).settings.tab_remoteControl).toBe('远程控制')
    })

    it('hosts the chat bots and the web-access poll; Integrations does not', () => {
      expect(SETTINGS_TABS).toContain('remoteControl')
      expect(settingsSource).toMatch(
        /settingsTab === 'remoteControl' \? \([\s\S]*?<ChatChannelsPanel /,
      )
      expect(settingsSource).toMatch(/<WebAccessPoll \/>/)
      expect(integrationsPanelSource).not.toMatch(/ChatChannelsPanel/)
      expect(integrationsPanelSource).not.toMatch(/WebAccessPoll/)
    })
  })

  describe('App.tsx state type', () => {
    it('settingsTab uses shared SettingsTab type', () => {
      // App.tsx and SettingsView.tsx must not duplicate the union;
      // App imports the canonical SettingsTab type and references it.
      expect(appSource).toMatch(
        /import\s*{[^}]*\btype\s+SettingsTab\b[^}]*}\s*from\s*['"]\.\/views\/SettingsView['"]/,
      )
      // The active tab is URL-derived now (TanStack Router), not
      // useState — App references the shared type and reads it from the
      // route (lib/route parseNav).
      expect(appSource).toMatch(/:\s*SettingsTab\b/)
      expect(appSource).toMatch(/parseNav|nav\.settingsTab/)
      // No legacy keys leak into App.tsx
      expect(appSource).not.toMatch(/['"]security['"]/)
      expect(appSource).not.toMatch(/['"]channels['"]/)
    })
  })
})
