import React from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api'
import { AccountPanel } from '../components/settings/AccountPanel'
import { GeneralPanel } from '../components/settings/GeneralPanel'
import { StoresPanel } from '../components/settings/StoresPanel'
import { EmailAccountsPanel } from '../components/settings/EmailAccountsPanel'
import { IntegrationsPanel } from '../components/settings/IntegrationsPanel'
import { ChatChannelsPanel } from '../components/settings/ChatChannelsPanel'
import { WebAccessPoll } from '../components/settings/WebAccessPoll'
import { VisionPanel } from '../components/settings/VisionPanel'
import { AiSetupGuide } from '../components/AiSetupGuide'
import { useAiSetupGuide } from '../hooks/useAiSetupGuide'
import { SETTINGS_TABS } from '../lib/route'
import type { AuthUser, Profile, EmailAccount, Store } from '../types'

export type SettingsTab =
  | 'stores'
  | 'general'
  | 'aiAgent'
  | 'email'
  | 'account'
  | 'integrations'
  | 'remoteControl'

interface SettingsViewProps {
  currentUser: AuthUser
  settingsTab: SettingsTab
  setSettingsTab: (tab: SettingsTab) => void
  allUsers: AuthUser[]
  showAddUser: boolean
  setShowAddUser: (v: boolean) => void
  newUserForm: { username: string; email: string; password: string; role: string }
  setNewUserForm: React.Dispatch<React.SetStateAction<{ username: string; email: string; password: string; role: string }>>
  createUser: () => void
  deleteUser: (userId: string, username: string) => void
  profiles: Profile[]
  setEditingProfile: (p: Profile | undefined) => void
  setShowProfileModal: (v: boolean) => void
  setCurrentUser: React.Dispatch<React.SetStateAction<AuthUser | null>>
  setSelectedProfileId: (id: string) => void
  deleteProfile: (id: string) => void
  emailAccounts: EmailAccount[]
  loadEmailAccounts: () => void
  stores: Store[]
  loadStores: () => void
  authRequired: boolean
  setAuthRequired: (v: boolean) => void
  loadUsers: () => void
}

export function SettingsView({
  currentUser,
  settingsTab,
  setSettingsTab,
  allUsers,
  showAddUser,
  setShowAddUser,
  newUserForm,
  setNewUserForm,
  createUser,
  deleteUser,
  profiles,
  setEditingProfile,
  setShowProfileModal,
  setCurrentUser,
  setSelectedProfileId,
  deleteProfile,
  emailAccounts,
  loadEmailAccounts,
  stores,
  loadStores,
  authRequired,
  setAuthRequired,
  loadUsers,
}: SettingsViewProps) {
  const { t } = useTranslation()
  return (
    <div className="flex-1 flex flex-col bg-gray-50 p-4 sm:p-6 overflow-y-auto">
      <h2 className="text-lg font-bold mb-4">{t('settings.title')}</h2>
      <div className="flex flex-wrap gap-x-2 gap-y-1 mb-4 border-b border-gray-200">
        {SETTINGS_TABS.map(tab => (
          <button
            key={tab}
            data-testid={`settings-tab-${tab}`}
            onClick={() => setSettingsTab(tab)}
            className={`px-3 py-2 text-sm font-medium border-b-2 -mb-px transition-colors whitespace-nowrap flex-shrink-0 ${
              settingsTab === tab
                ? 'border-indigo-600 text-indigo-600'
                : 'border-transparent text-gray-500 hover:text-gray-700'
            }`}
          >
            {t(`settings.tab_${tab}`)}
          </button>
        ))}
      </div>

      {settingsTab === 'stores' ? (
        <StoresPanel
          stores={stores}
          loadStores={loadStores}
          emailAccounts={emailAccounts}
          loadEmailAccounts={loadEmailAccounts}
        />
      ) : settingsTab === 'general' ? (
        <GeneralPanel currentUser={currentUser} setCurrentUser={setCurrentUser} />
      ) : settingsTab === 'account' ? (
        <AccountPanel
          currentUser={currentUser}
          setCurrentUser={setCurrentUser}
          authRequired={authRequired}
          setAuthRequired={setAuthRequired}
          allUsers={allUsers}
          showAddUser={showAddUser}
          setShowAddUser={setShowAddUser}
          newUserForm={newUserForm}
          setNewUserForm={setNewUserForm}
          createUser={createUser}
          deleteUser={deleteUser}
          loadUsers={loadUsers}
        />
      ) : settingsTab === 'email' ? (
        <EmailAccountsPanel emailAccounts={emailAccounts} loadEmailAccounts={loadEmailAccounts} stores={stores} isAdmin={currentUser?.role === 'admin'} />
      ) : settingsTab === 'aiAgent' ? (
        <div className="space-y-4">
          <AiTabGuide currentUser={currentUser} profiles={profiles} />
          <div className="bg-white rounded-lg border border-gray-200 p-4">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-sm">{t('settings.aiProfiles')}</h3>
              <button
                data-tour="add-model"
                onClick={() => { setEditingProfile(undefined); setShowProfileModal(true) }}
                className="px-3 py-1 bg-indigo-600 text-white text-sm rounded hover:bg-indigo-700"
              >
                {t('profiles.create')}
              </button>
            </div>
            <p className="text-xs text-gray-500 mb-3">{t('profiles.description')}</p>

            {/* Default Profile */}
            <div className={`border rounded-lg p-3 mb-2 ${currentUser?.default_profile_id === 'default' ? 'border-indigo-300 bg-indigo-50/30' : 'border-gray-200'}`}>
              <div className="flex items-center justify-between">
                <div>
                  <p className="font-medium text-sm">{t('profiles.default')}{currentUser?.default_profile_id === 'default' && <span className="ml-1.5 text-xs text-indigo-600">★ {t('profiles.isDefault')}</span>}</p>
                  <p className="text-xs text-gray-500">{t('profiles.defaultDescription')}</p>
                </div>
                <div className="flex gap-2 items-center">
                  {currentUser?.default_profile_id !== 'default' && (
                    <button
                      onClick={async () => {
                        try {
                          await api.patch('/api/profiles/default/set-default')
                          setCurrentUser(prev => prev ? { ...prev, default_profile_id: 'default' } : prev)
                          setSelectedProfileId('default')
                        } catch { /* ignore */ }
                      }}
                      className="px-2 py-1 text-xs border border-indigo-300 text-indigo-600 rounded hover:bg-indigo-50"
                    >
                      {t('profiles.setDefault')}
                    </button>
                  )}
                  <span className="text-xs text-gray-400">{t('profiles.builtIn')}</span>
                </div>
              </div>
            </div>

            {/* Custom Profiles */}
            {profiles.filter(p => p.id !== 'default').map(profile => (
              <div key={profile.id} className={`border rounded-lg p-3 mb-2 ${currentUser?.default_profile_id === profile.id ? 'border-indigo-300 bg-indigo-50/30' : 'border-gray-200'}`}>
                <div className="flex items-center justify-between">
                  <div>
                    <p className="font-medium text-sm">{profile.name}{currentUser?.default_profile_id === profile.id && <span className="ml-1.5 text-xs text-indigo-600">★ {t('profiles.isDefault')}</span>}</p>
                    <p className="text-xs text-gray-500">{profile.description || t('profiles.noDescription')}</p>
                    {profile.env && Object.keys(profile.env).length > 0 && (
                      <p className="text-xs text-gray-400 mt-1">
                        {Object.keys(profile.env).length} {t('profiles.envVars')}
                      </p>
                    )}
                    {profile.context_window_missing && (
                      <button
                        type="button"
                        data-testid="profile-window-missing"
                        onClick={() => { setEditingProfile(profile); setShowProfileModal(true) }}
                        className="mt-1.5 inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs text-amber-800 hover:bg-amber-100"
                      >
                        ⚠ {t('profiles.windowMissing')}
                      </button>
                    )}
                  </div>
                  <div className="flex gap-2">
                    {currentUser?.default_profile_id !== profile.id && (
                      <button
                        onClick={async () => {
                          try {
                            await api.patch(`/api/profiles/${profile.id}/set-default`)
                            setCurrentUser(prev => prev ? { ...prev, default_profile_id: profile.id } : prev)
                            setSelectedProfileId(profile.id)
                          } catch { /* ignore */ }
                        }}
                        className="px-2 py-1 text-xs border border-indigo-300 text-indigo-600 rounded hover:bg-indigo-50"
                      >
                        {t('profiles.setDefault')}
                      </button>
                    )}
                    <button
                      onClick={() => { setEditingProfile(profile); setShowProfileModal(true) }}
                      className="px-2 py-1 text-xs border border-gray-300 rounded hover:bg-gray-50"
                    >
                      {t('common.edit')}
                    </button>
                    <button
                      onClick={() => {
                        if (confirm(t('profiles.confirmDelete', { name: profile.name }))) {
                          deleteProfile(profile.id)
                        }
                      }}
                      className="px-2 py-1 text-xs border border-red-300 text-red-600 rounded hover:bg-red-50"
                    >
                      {t('common.delete')}
                    </button>
                  </div>
                </div>
              </div>
            ))}

            {profiles.length === 0 && (
              <p className="text-sm text-gray-500 text-center py-4">{t('profiles.noProfiles')}</p>
            )}

            {/* Sync pinned schedules on default change */}
            <div className="flex items-center justify-between p-3 bg-gray-50 rounded-lg gap-3 mt-3">
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium">{t('profiles.syncSchedulesTitle')}</p>
                <p className="text-xs text-gray-500">{t('profiles.syncSchedulesDesc')}</p>
              </div>
              <label className="inline-flex items-center cursor-pointer">
                <input
                  type="checkbox"
                  className="sr-only peer"
                  checked={currentUser?.sync_profile_to_schedules ?? false}
                  onChange={async e => {
                    const newVal = e.target.checked
                    try {
                      await api.patch('/api/auth/me/profile', { sync_profile_to_schedules: newVal })
                      setCurrentUser(prev => prev ? { ...prev, sync_profile_to_schedules: newVal } : prev)
                    } catch { /* ignore */ }
                  }}
                />
                <span className="w-10 h-5 bg-gray-300 rounded-full relative transition-colors peer-checked:bg-indigo-600">
                  <span className={`absolute top-0.5 left-0.5 w-4 h-4 bg-white rounded-full transition-transform ${currentUser?.sync_profile_to_schedules ? 'translate-x-5' : ''}`}></span>
                </span>
              </label>
            </div>
          </div>

          <VisionPanel isAdmin={currentUser?.role === 'admin'} />
        </div>
      ) : settingsTab === 'integrations' ? (
        <IntegrationsPanel isAdmin={currentUser?.role === 'admin'} />
      ) : settingsTab === 'remoteControl' ? (
        <div className="space-y-4">
          <ChatChannelsPanel isAdmin={currentUser?.role === 'admin'} />
          <WebAccessPoll />
        </div>
      ) : null}

    </div>
  )
}

/** The "click here to add a model" highlight for this tab. */
function AiTabGuide({ currentUser, profiles }: { currentUser: AuthUser; profiles: Profile[] }) {
  const guide = useAiSetupGuide(currentUser?.default_profile_id, profiles.map(p => p.id).join(','))
  return <AiSetupGuide guide={guide} />
}
