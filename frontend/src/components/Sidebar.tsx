import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { RestartNeededNotice } from './RestartNeededNotice'
import { OnboardingGuide } from './OnboardingGuide'
import { useOnboardingGuide } from '../hooks/useOnboardingGuide'
import type { WsFolders } from '../hooks/useWsFolders'
import { LanguageSwitcher, Tooltip, WsFileItem } from './ui'
import { SkillItem } from './SkillItem'
import { StoreFilesSection, WsFoldButton, WsReadErrorRow } from './WorkspaceStoreSections'
import { WS_FOLD, isWsOpen } from '../lib/wsFold'
import { unreadableUnder } from '../lib/wsReadErrors'
import { api } from '../api'
import { vendorBackendOptions } from '../lib/vendorOptions'
import { findStoreNameCollision } from '../lib/storeNameCollision'
import type { Store, AuthUser, AppView, ServerPlatform, UpdateStatus, WsStructured, BrowserVendor, VendorStoreRef, ZiniaoAccount, ZiniaoBrowserProfile } from '../types'
import { InstallIdBadge } from './InstallIdBadge'
import { VendorSection } from './VendorSection'
import { ZiniaoSection } from './StorePickers'
import { UpdateChip } from './UpdateChip'
import { DocsHelpLink, DocsIconButton } from './ui/DocsHelpLink'
import { FeedbackButton } from './ui/FeedbackButton'
import { docsHelpUrl } from '../lib/docsHelp'

const TOP_NAV_ACTION_CLASS = 'inline-flex h-6 w-6 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-1'

interface SidebarProps {
  // Mobile drawer control (desktop leaves these at defaults)
  isMobile: boolean
  navOpen: boolean
  closeNav: () => void
  currentUser: AuthUser
  appView: AppView
  setAppView: (v: AppView) => void
  handleLogout: () => void
  authRequired: boolean
  // Store list
  stores: Store[]
  selectedStore: Store | null
  showAllTasks: boolean
  selectStore: (store: Store) => void
  selectAllTasks: () => void
  // Store creation
  showCreateStore: boolean
  setShowCreateStore: (v: boolean) => void
  createStore: () => void
  creatingStore: boolean
  createStoreError: string
  setCreateStoreError: (v: string) => void
  newStoreName: string
  setNewStoreName: (v: string) => void
  newStoreBackend: string
  setNewStoreBackend: (v: string) => void
  showProxy: boolean
  setShowProxy: (v: boolean) => void
  newStoreProxyServer: string
  setNewStoreProxyServer: (v: string) => void
  newStoreProxyBypass: string
  setNewStoreProxyBypass: (v: string) => void
  // Ziniao
  ziniaoAccounts: ZiniaoAccount[]
  selectedZiniaoAccountId: string
  setSelectedZiniaoAccountId: (v: string) => void
  ziniaoBrowsers: ZiniaoBrowserProfile[]
  selectedBrowserOauth: string
  setSelectedBrowserOauth: (v: string) => void
  fetchingBrowsers: boolean
  browserFetchError: string
  setBrowserFetchError: (v: string) => void
  fetchBrowserProfiles: (accountId: string) => void
  ziniaoStartingSecs: number
  // Browser vendors (generic picker state, from useBrowserVendor): the
  // registry metadata plus the active vendor's store list.
  vendors: BrowserVendor[] | null
  vendorStores: VendorStoreRef[]
  vendorError: string
  vendorErrorMessage?: string
  fetchingVendorStores: boolean
  fetchVendorStores: () => void
  resetVendorStores: () => void
  serverPlatform: ServerPlatform | null; serverVersion: string; installId: string
  // In-app update (footer chip; clicking opens the update modal)
  updateStatus: UpdateStatus | null
  onOpenUpdate: () => void
  showAddAccount: boolean
  setShowAddAccount: (v: boolean) => void
  showAccountPassword: boolean
  setShowAccountPassword: React.Dispatch<React.SetStateAction<boolean>>
  editingAccountId: string
  setEditingAccountId: (v: string) => void
  newAccount: { name: string; company: string; username: string; password: string }
  setNewAccount: React.Dispatch<React.SetStateAction<{ name: string; company: string; username: string; password: string }>>
  createZiniaoAccount: () => void
  updateZiniaoAccount: () => void
  deleteZiniaoAccount: (id: string) => void
  // Workspace
  wsStructured: WsStructured | null
  wsFolders: WsFolders
  wsSelectedFile: string | null
  wsFoldToggles: Set<string>
  wsExpandedSkills: Set<string>
  toggleWsFold: (key: string) => void
  toggleSkillExpanded: (slug: string) => void
  openWsFile: (path: string) => void
  deleteWsFile: (path: string) => void
  wsNewFileName: string
  setWsNewFileName: (v: string) => void
  wsNewFileSection: string | null
  setWsNewFileSection: (v: string | null) => void
  createWsFile: (section: string, fileName: string) => void
  syncProjectKnowledge: () => void
  wsSyncing: boolean
  wsSyncMeta: Record<string, unknown> | null
  loadWsStructured: () => void
  syncBuiltinSkills: () => void
  wsSkillsSyncing: boolean
}

export function Sidebar(props: SidebarProps) {
  const { t, i18n } = useTranslation()
  const {
    isMobile, navOpen, closeNav,
    currentUser, appView, setAppView, handleLogout, authRequired,
    stores, selectedStore, showAllTasks, selectStore, selectAllTasks,
    showCreateStore, setShowCreateStore, createStore,
    creatingStore, createStoreError, setCreateStoreError,
    newStoreName, setNewStoreName, newStoreBackend, setNewStoreBackend,
    showProxy, setShowProxy,
    newStoreProxyServer, setNewStoreProxyServer, newStoreProxyBypass, setNewStoreProxyBypass,
    ziniaoAccounts, selectedZiniaoAccountId, setSelectedZiniaoAccountId,
    ziniaoBrowsers, selectedBrowserOauth, setSelectedBrowserOauth,
    fetchingBrowsers, browserFetchError, setBrowserFetchError,
    fetchBrowserProfiles, ziniaoStartingSecs,
    vendors, vendorStores, vendorError, vendorErrorMessage,
    fetchingVendorStores, fetchVendorStores, resetVendorStores,
    serverPlatform, serverVersion, installId,
    updateStatus, onOpenUpdate,
    showAddAccount, setShowAddAccount, showAccountPassword, setShowAccountPassword,
    editingAccountId, setEditingAccountId, newAccount, setNewAccount,
    createZiniaoAccount, updateZiniaoAccount, deleteZiniaoAccount,
    wsStructured, wsFolders,
    wsSelectedFile, wsFoldToggles, wsExpandedSkills,
    toggleWsFold, toggleSkillExpanded, openWsFile, deleteWsFile,
    wsNewFileName, setWsNewFileName, wsNewFileSection, setWsNewFileSection,
    createWsFile, syncProjectKnowledge, wsSyncing, wsSyncMeta, loadWsStructured,
    syncBuiltinSkills, wsSkillsSyncing,
  } = props

  // The first-run guide lives here, not in App: Sidebar already owns
  // currentUser, stays mounted on mobile (the drawer is a transform,
  // not a conditional render), and App.tsx must keep a zero diff for
  // the routing branch. OnboardingGuide portals to document.body, so
  // the drawer's CSS transform can't trap the fixed overlay.
  const guide = useOnboardingGuide(currentUser)

  /* Resizable sidebar: drag the right edge; width persists locally. */
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    const saved = Number(localStorage.getItem('vs.sidebarWidth'))
    return saved >= 200 && saved <= 560 ? saved : 256
  })
  const startSidebarResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const startX = e.clientX
    const startW = sidebarWidth
    const onMove = (ev: MouseEvent) => {
      const w = Math.min(560, Math.max(200, startW + ev.clientX - startX))
      setSidebarWidth(w)
    }
    const onUp = (ev: MouseEvent) => {
      const w = Math.min(560, Math.max(200, startW + ev.clientX - startX))
      localStorage.setItem('vs.sidebarWidth', String(w))
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  // Mobile: fixed slide-in drawer (off-canvas when closed). Desktop:
  // resident, resizable column. Width/resize-handle apply to desktop only.
  const rootClass = isMobile
    ? `fixed inset-y-0 left-0 z-50 w-[86%] max-w-xs bg-white border-r border-gray-200 flex flex-col transform transition-transform duration-200 ${navOpen ? 'translate-x-0' : '-translate-x-full'}`
    : 'relative bg-white border-r border-gray-200 flex flex-col flex-shrink-0'
  return (
    <div className={rootClass} style={isMobile ? undefined : { width: sidebarWidth }}>
      {!isMobile && (
        <div
          onMouseDown={startSidebarResize}
          className="absolute top-0 right-0 w-1.5 h-full cursor-col-resize z-10 hover:bg-indigo-200/60 active:bg-indigo-300/60"
          title="drag to resize"
        />
      )}
      {isMobile && (
        <button
          onClick={closeNav}
          className="absolute top-3 right-3 z-10 w-8 h-8 flex items-center justify-center rounded-lg text-gray-400 hover:bg-gray-100"
          aria-label={t('common.close', 'Close')}
        >
          <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
        </button>
      )}
      <div className="p-4 border-b border-gray-200">
        <div className="flex items-center justify-between mb-2">
          {/* The icon-button side never wraps or shrinks (a wrapped
              "中文" language button was the round-3 bug). The brand is
              NEVER truncated — it may wrap to two lines when tight, as
              on main; the version label is what gives way (min-w-0 +
              truncate: it ellipses, never pushing the buttons or
              cutting the title). */}
          <div className="flex items-baseline gap-1 min-w-0">
            <h1 className="text-lg font-bold leading-tight">Vibe Seller</h1>
            {serverVersion && <span className="text-[10px] text-gray-400 min-w-0 truncate" title={`Server: ${serverVersion}`}>v{serverVersion.slice(0, 14)}</span>}
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <LanguageSwitcher />
            <Tooltip label={t('onboarding.taskDocs')}>
              <a
                data-testid="nav-guide"
                href={docsHelpUrl('taskScopes', i18n.language)}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={t('onboarding.taskDocs')}
                className={`${TOP_NAV_ACTION_CLASS} hover:text-gray-700`}
              >
                <svg aria-hidden="true" className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.992.54-.992 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
              </a>
            </Tooltip>
            <FeedbackButton version={serverVersion} platform={serverPlatform || undefined} />
            {currentUser.role === 'admin' && (
              <Tooltip label={t('settings.title')}>
                <button data-testid="nav-settings" onClick={() => setAppView('settings')} aria-label={t('settings.title')} className={`${TOP_NAV_ACTION_CLASS} hover:text-gray-700`}>
                  <svg aria-hidden="true" className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.066 2.573c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.573 1.066c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.066-2.573c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" /><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /></svg>
                </button>
              </Tooltip>
            )}
            {authRequired && (
              <Tooltip label={t('auth.signOut')}>
                <button onClick={handleLogout} aria-label={t('auth.signOut')} className={`${TOP_NAV_ACTION_CLASS} hover:text-red-600`}>
                  <svg aria-hidden="true" className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" /></svg>
                </button>
              </Tooltip>
            )}
          </div>
        </div>
        <InstallIdBadge installId={installId} />
        <div className="text-xs text-gray-500 mb-2 truncate">{currentUser.username} <span className="text-gray-400">({currentUser.role})</span></div>
        <div className="flex bg-gray-100 rounded-lg p-0.5">
          {(['tasks', 'workspace'] as const).map(v => (
            <button
              key={v}
              onClick={() => { setAppView(v); closeNav() }}
              className={`flex-1 px-2 py-1 text-xs font-medium rounded-md transition-colors ${appView === v ? 'bg-white shadow text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}
            >
              {t(`navigation.${v}`)}
            </button>
          ))}
        </div>
      </div>

      {appView === 'tasks' ? (
        <>
          <div className="p-3">
            <button
              data-tour="new-store"
              onClick={() => setShowCreateStore(true)}
              className="w-full px-3 py-2 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700"
            >
              + {t('settings.newStore')}
            </button>
          </div>
          {showCreateStore && (
            <StoreCreationForm
              newStoreName={newStoreName} setNewStoreName={setNewStoreName}
              newStoreBackend={newStoreBackend} setNewStoreBackend={setNewStoreBackend}
              showProxy={showProxy} setShowProxy={setShowProxy}
              newStoreProxyServer={newStoreProxyServer} setNewStoreProxyServer={setNewStoreProxyServer}
              newStoreProxyBypass={newStoreProxyBypass} setNewStoreProxyBypass={setNewStoreProxyBypass}
              ziniaoAccounts={ziniaoAccounts}
              selectedZiniaoAccountId={selectedZiniaoAccountId} setSelectedZiniaoAccountId={setSelectedZiniaoAccountId}
              ziniaoBrowsers={ziniaoBrowsers}
              selectedBrowserOauth={selectedBrowserOauth} setSelectedBrowserOauth={setSelectedBrowserOauth}
              fetchingBrowsers={fetchingBrowsers} browserFetchError={browserFetchError}
              setBrowserFetchError={setBrowserFetchError}
              fetchBrowserProfiles={fetchBrowserProfiles} ziniaoStartingSecs={ziniaoStartingSecs}
              vendors={vendors}
              vendorStores={vendorStores} vendorError={vendorError}
              vendorErrorMessage={vendorErrorMessage}
              fetchingVendorStores={fetchingVendorStores} fetchVendorStores={fetchVendorStores}
              resetVendorStores={resetVendorStores}
              serverPlatform={serverPlatform}
              showAddAccount={showAddAccount} setShowAddAccount={setShowAddAccount}
              showAccountPassword={showAccountPassword} setShowAccountPassword={setShowAccountPassword}
              editingAccountId={editingAccountId} setEditingAccountId={setEditingAccountId}
              newAccount={newAccount} setNewAccount={setNewAccount}
              createZiniaoAccount={createZiniaoAccount} updateZiniaoAccount={updateZiniaoAccount}
              deleteZiniaoAccount={deleteZiniaoAccount}
              createStore={createStore} setShowCreateStore={setShowCreateStore}
              creatingStore={creatingStore} createStoreError={createStoreError}
              setCreateStoreError={setCreateStoreError}
              isAdmin={currentUser?.role === 'admin'}
              stores={stores}
            />
          )}
          <div className="flex-1 overflow-y-auto">
            {stores.map(store => (
              <button
                key={store.id}
                onClick={() => selectStore(store)}
                className={`w-full text-left px-4 py-3 hover:bg-gray-50 border-b border-gray-100 ${selectedStore?.id === store.id && !showAllTasks ? 'bg-indigo-50 border-l-4 border-l-indigo-600' : ''}`}
              >
                <div className="ph-sensitive font-medium text-sm">{store.name}</div>
                <div className="text-xs text-gray-500">{store.browser_backend}</div>
              </button>
            ))}
            {stores.length === 0 && (
              <div className="p-4 text-sm text-gray-400 text-center">{t('navigation.stores')}</div>
            )}
            <button
              data-tour="all-stores"
              onClick={() => selectAllTasks()}
              className={`w-full text-left px-4 py-3 hover:bg-gray-50 border-b border-gray-100 ${showAllTasks ? 'bg-indigo-50 border-l-4 border-l-indigo-600' : ''}`}
            >
              <div className="font-medium text-sm">{t('tasks.allStores')}</div>
              <div className="text-xs text-gray-500">{t('tasks.noStore')}</div>
            </button>
          </div>
        </>
      ) : appView === 'workspace' ? (
        <WorkspaceSidebar
          wsStructured={wsStructured} wsSelectedFile={wsSelectedFile}
          wsFolders={wsFolders}
          wsFoldToggles={wsFoldToggles} wsExpandedSkills={wsExpandedSkills}
          toggleWsFold={toggleWsFold} toggleSkillExpanded={toggleSkillExpanded}
          openWsFile={openWsFile} deleteWsFile={deleteWsFile}
          wsNewFileName={wsNewFileName} setWsNewFileName={setWsNewFileName}
          wsNewFileSection={wsNewFileSection} setWsNewFileSection={setWsNewFileSection}
          createWsFile={createWsFile}
          syncProjectKnowledge={syncProjectKnowledge} wsSyncing={wsSyncing}
          wsSyncMeta={wsSyncMeta} loadWsStructured={loadWsStructured}
          syncBuiltinSkills={syncBuiltinSkills} wsSkillsSyncing={wsSkillsSyncing}
        />
      ) : (
        // Settings navigates via the top tabs in the main panel; the
        // sidebar body stays empty here (the old lone "user management"
        // link was a vestige of the pre-tab layout).
        <div className="flex-1 overflow-y-auto" />
      )}
      <OnboardingGuide guide={guide} />
      {/* Footer entry: shown whenever an in-app update is in flight
          (downloading / ready / restarting), in every view. */}
      <UpdateChip status={updateStatus} onOpen={onOpenUpdate} />
    </div>
  )
}

// ─── Store creation sub-component (inline) ───────────
function StoreCreationForm(props: {
  newStoreName: string; setNewStoreName: (v: string) => void
  newStoreBackend: string; setNewStoreBackend: (v: string) => void
  showProxy: boolean; setShowProxy: (v: boolean) => void
  newStoreProxyServer: string; setNewStoreProxyServer: (v: string) => void
  newStoreProxyBypass: string; setNewStoreProxyBypass: (v: string) => void
  ziniaoAccounts: ZiniaoAccount[]
  selectedZiniaoAccountId: string; setSelectedZiniaoAccountId: (v: string) => void
  ziniaoBrowsers: ZiniaoBrowserProfile[]
  selectedBrowserOauth: string; setSelectedBrowserOauth: (v: string) => void
  fetchingBrowsers: boolean; browserFetchError: string
  setBrowserFetchError: (v: string) => void
  fetchBrowserProfiles: (accountId: string) => void
  ziniaoStartingSecs: number; serverPlatform: ServerPlatform | null
  vendors: BrowserVendor[] | null
  vendorStores: VendorStoreRef[]; vendorError: string; vendorErrorMessage?: string
  fetchingVendorStores: boolean; fetchVendorStores: () => void
  resetVendorStores: () => void
  showAddAccount: boolean; setShowAddAccount: (v: boolean) => void
  showAccountPassword: boolean; setShowAccountPassword: React.Dispatch<React.SetStateAction<boolean>>
  editingAccountId: string; setEditingAccountId: (v: string) => void
  newAccount: { name: string; company: string; username: string; password: string }
  setNewAccount: React.Dispatch<React.SetStateAction<{ name: string; company: string; username: string; password: string }>>
  createZiniaoAccount: () => void; updateZiniaoAccount: () => void
  deleteZiniaoAccount: (id: string) => void
  createStore: () => void; setShowCreateStore: (v: boolean) => void
  creatingStore: boolean; createStoreError: string
  setCreateStoreError: (v: string) => void
  isAdmin: boolean
  stores: Store[]
}) {
  const { t, i18n } = useTranslation()
  const p = props
  // Backend options come from the vendor registry (lib/vendorOptions):
  // selectable vendors for this server's platform, in registration
  // order. The label of an anti-detect vendor carries the "(browser)"
  // suffix like before.
  const displayName = (v: BrowserVendor) =>
    (i18n.language || 'en').startsWith('zh') ? v.display_name_zh : v.display_name_en
  const options = vendorBackendOptions(p.vendors, p.serverPlatform)
  // The active vendor's section: ziniao keeps its own picker (registry
  // metadata only until its migration); every other profile-listing
  // vendor renders the generic section.
  const activeVendor = (p.vendors || []).find(v => v.key === p.newStoreBackend) || null
  const genericVendor = activeVendor && activeVendor.picker_kind === 'generic' && activeVendor.lists_profiles
    ? activeVendor
    : null
  const setupDocs = activeVendor?.kind !== 'plain' && activeVendor?.docs?.setup
  const collision = findStoreNameCollision(p.newStoreName, p.stores)
  const collisionError = collision
    ? t('settings.storeNameCollision', { name: collision.store.name, slug: collision.slug })
    : ''
  const createError = collisionError || p.createStoreError
  return (
    <div className="px-3 pb-3">
      <input
        value={p.newStoreName}
        onChange={e => { p.setNewStoreName(e.target.value); p.setCreateStoreError('') }}
        onKeyDown={e => e.key === 'Enter' && !p.creatingStore && !collision && p.newStoreBackend === 'chrome' && p.createStore()}
        placeholder={t('settings.storeName') + '...'}
        className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm mb-2"
        autoFocus
      />
      {!p.newStoreName.trim() && (
        <p className="text-xs text-amber-600 mb-1">{t('settings.enterStoreNameFirst')}</p>
      )}
      {createError && (
        <p role="alert" className="text-[11px] text-red-600 mb-2 break-words">{createError}</p>
      )}
      <select
        value={p.newStoreBackend}
        onChange={e => { p.setNewStoreBackend(e.target.value); p.setCreateStoreError('') }}
        disabled={!p.newStoreName.trim()}
        aria-label={t('tasks.browserBackend')}
        className={`w-full px-3 py-2 border border-gray-300 rounded-lg text-sm mb-2 bg-white ${!p.newStoreName.trim() ? 'opacity-50 cursor-not-allowed' : ''}`}
      >
        {options.map(v => (
          <option key={v.key} value={v.key}>
            {v.kind === 'plain' ? displayName(v) : `${displayName(v)} (${t('tasks.browserBackend')})`}
          </option>
        ))}
      </select>
      {setupDocs && (
        <div className="-mt-1 mb-2">
          <DocsHelpLink urls={setupDocs} label={t('settings.browserSetupGuide')} />
        </div>
      )}
      {p.newStoreBackend === 'chrome' && (
        <div className="mb-2">
          <label className="flex items-center gap-2 text-xs text-gray-600 cursor-pointer mb-1">
            <input
              type="checkbox"
              checked={p.showProxy}
              onChange={e => p.setShowProxy(e.target.checked)}
              className="rounded border-gray-300"
            />
            {t('settings.needProxy')}
          </label>
          {p.showProxy && (
            <div className="space-y-1">
              <input
                value={p.newStoreProxyServer}
                onChange={e => p.setNewStoreProxyServer(e.target.value)}
                placeholder={`${t('settings.proxyServer')} (http://127.0.0.1:7890)`}
                className="w-full px-2 py-1.5 border border-gray-300 rounded text-xs"
              />
              <input
                value={p.newStoreProxyBypass}
                onChange={e => p.setNewStoreProxyBypass(e.target.value)}
                placeholder={`${t('settings.proxyBypass')} (.amazon.com,.google.com)`}
                className="w-full px-2 py-1.5 border border-gray-300 rounded text-xs"
              />
              <p className="text-[10px] text-gray-400">{t('settings.proxyHint')}</p>
            </div>
          )}
        </div>
      )}
      {p.newStoreBackend === 'ziniao' && (
        // Ziniao keeps its own picker (R6: registry metadata only until
        // its migration) — the one deliberate per-vendor branch.
        <ZiniaoSection {...p} isAdmin={p.isAdmin} />
      )}
      {genericVendor && (
        <VendorSection
          vendor={genericVendor}
          selectedRef={p.selectedBrowserOauth}
          setSelectedRef={p.setSelectedBrowserOauth}
          stores={p.vendorStores}
          error={p.vendorError}
          errorMessage={p.vendorErrorMessage}
          fetching={p.fetchingVendorStores}
          fetchStores={p.fetchVendorStores}
          resetStores={p.resetVendorStores}
          allStores={p.stores}
        />
      )}
      <div className="flex gap-2">
        {(() => {
          const nameEmpty = !p.newStoreName.trim()
          const ziniaoIncomplete = p.newStoreBackend === 'ziniao' && (!p.selectedZiniaoAccountId || !p.selectedBrowserOauth || p.fetchingBrowsers || !!p.browserFetchError)
          const vendorIncomplete = !!genericVendor && (!p.selectedBrowserOauth || p.fetchingVendorStores || !!p.vendorError)
          const disabled = nameEmpty || !!collision || p.creatingStore || ziniaoIncomplete || vendorIncomplete
          return <button
            onClick={p.createStore}
            disabled={disabled}
            aria-busy={p.creatingStore}
            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded text-sm ${disabled ? 'bg-gray-300 text-gray-500 cursor-not-allowed' : 'bg-green-600 text-white hover:bg-green-700'}`}
          >
            {p.creatingStore && <span data-testid="store-create-spinner" aria-hidden="true" className="w-3.5 h-3.5 border-2 border-current border-t-transparent rounded-full animate-spin" />}
            {p.creatingStore ? t('settings.creatingStore') : t('common.create')}
          </button>
        })()}
        <button onClick={() => p.setShowCreateStore(false)} className="px-3 py-1 bg-gray-300 rounded text-sm">{t('common.cancel')}</button>
      </div>
    </div>
  )
}


// ─── Reusable skill item renderer ─────────────────────
// ─── Workspace sidebar tree ──────────────────────────
export function WorkspaceSidebar(props: {
  wsStructured: WsStructured | null; wsSelectedFile: string | null
  wsFolders: WsFolders
  wsFoldToggles: Set<string>; wsExpandedSkills: Set<string>
  toggleWsFold: (key: string) => void; toggleSkillExpanded: (slug: string) => void
  openWsFile: (path: string) => void; deleteWsFile: (path: string) => void
  wsNewFileName: string; setWsNewFileName: (v: string) => void
  wsNewFileSection: string | null; setWsNewFileSection: (v: string | null) => void
  createWsFile: (section: string, fileName: string) => void
  syncProjectKnowledge: () => void; wsSyncing: boolean
  wsSyncMeta: Record<string, unknown> | null
  loadWsStructured: () => void
  syncBuiltinSkills: () => void; wsSkillsSyncing: boolean
}) {
  const { t } = useTranslation()
  const p = props
  const [skillsTab, setSkillsTab] = useState<'builtin' | 'myskills'>('myskills')

  const builtinSkills = p.wsStructured?.skills.filter(s => s.source === 'builtin') ?? []
  const customSkills = p.wsStructured?.skills.filter(s => s.source === 'custom') ?? []
  const importedSkills = p.wsStructured?.skills.filter(s => s.source === 'imported') ?? []
  // A part the listing could not read shows its message in place.
  const readErrors = p.wsStructured?.errors
  const skillsUnreadable = unreadableUnder(readErrors, '.claude/skills')
  const knowledgeUnreadable = unreadableUnder(readErrors, 'knowledge')
  const projectKnowledgeUnreadable = [
    ...knowledgeUnreadable.filter(f => f === ''),
    ...unreadableUnder(readErrors, 'knowledge/project'),
  ]
  const localKnowledgeUnreadable = knowledgeUnreadable.filter(f => f !== 'project' && !f.startsWith('project/'))
  const skillsOpen = isWsOpen(p.wsFoldToggles, WS_FOLD.skills)
  const officialOpen = isWsOpen(p.wsFoldToggles, WS_FOLD.officialKnowledge)
  const myKnowledgeOpen = isWsOpen(p.wsFoldToggles, WS_FOLD.myKnowledge)
  // An action on a folded section (a tab, +, sync) opens it first, so
  // what it shows is on screen.
  const openSection = (key: string, open: boolean) => { if (!open) p.toggleWsFold(key) }

  const uninstallSkill = async (slug: string) => {
    if (!confirm(t('workspace.uninstallSkillConfirm', { name: slug }))) return
    await api.del(`/api/workspace/skills/${encodeURIComponent(slug)}`)
    await p.loadWsStructured()
  }

  const getOriginDomain = (url?: string): string => {
    if (!url) return t('workspace.importedBadge')
    try { return new URL(url).hostname } catch { return t('workspace.importedBadge') }
  }

  return (
    <div className="flex-1 overflow-y-auto">
      {/* Skills section */}
      <div className="border-b border-gray-100">
        <div className="px-3 pt-2 pb-1 flex items-center justify-between">
          <div className="flex items-center gap-0">
            <WsFoldButton open={skillsOpen} onToggle={() => p.toggleWsFold(WS_FOLD.skills)} className="pr-1">
              <span className="sr-only">{t('workspace.skills')}</span>
            </WsFoldButton>
            <button
              onClick={() => { setSkillsTab('builtin'); openSection(WS_FOLD.skills, skillsOpen) }}
              className={`px-2 py-0.5 text-xs font-semibold uppercase tracking-wider border-b-2 transition-colors ${skillsTab === 'builtin' ? 'text-indigo-600 border-indigo-600' : 'text-gray-400 border-transparent hover:text-gray-600'}`}
            >{t('workspace.builtinTab')}</button>
            <button
              onClick={() => { setSkillsTab('myskills'); openSection(WS_FOLD.skills, skillsOpen) }}
              className={`px-2 py-0.5 text-xs font-semibold uppercase tracking-wider border-b-2 transition-colors ${skillsTab === 'myskills' ? 'text-indigo-600 border-indigo-600' : 'text-gray-400 border-transparent hover:text-gray-600'}`}
            >{t('workspace.mySkillsTab')}</button>
            <DocsIconButton topic="knowledgePage" className="ml-1" />
          </div>
          <div className="flex items-center gap-1">
            {skillsTab === 'builtin' && (
              <button
                onClick={() => { openSection(WS_FOLD.skills, skillsOpen); p.syncBuiltinSkills() }}
                disabled={p.wsSkillsSyncing}
                className={`text-gray-400 hover:text-indigo-600 text-[10px] leading-none ${p.wsSkillsSyncing ? 'animate-spin' : ''}`}
                title={t('workspace.syncSkills')}
              >&#8635;</button>
            )}
            {skillsTab === 'myskills' && (
              <button
                onClick={() => { openSection(WS_FOLD.skills, skillsOpen); p.setWsNewFileSection(p.wsNewFileSection === '_skill_create' ? null : '_skill_create') }}
                className="text-gray-400 hover:text-indigo-600 text-sm leading-none"
                title={t('workspace.createSkill')}
              >+</button>
            )}
          </div>
        </div>
        {skillsOpen && (
          <>
            <p className="px-3 pb-2 text-[10px] text-gray-400 leading-tight">{t('workspace.skillsHint')}</p>
            {skillsUnreadable.map(folder => <WsReadErrorRow key={folder} folder={folder || undefined} onRetry={p.loadWsStructured} />)}

            {/* Built-in tab content */}
            {skillsTab === 'builtin' && (
              <>
                {builtinSkills.map(skill => (
                  <SkillItem
                    key={skill.slug + skill.source}
                    skill={skill}
                    badge={<span className="text-[9px] bg-indigo-100 text-indigo-700 px-1.5 py-0.5 rounded-full flex-shrink-0">{t('workspace.builtinBadge')}</span>}
                    expanded={p.wsExpandedSkills.has(skill.slug)}
                    toggleExpanded={() => p.toggleSkillExpanded(skill.slug)}
                    wsSelectedFile={p.wsSelectedFile}
                    openWsFile={p.openWsFile}
                    deleteWsFile={p.deleteWsFile}
                  />
                ))}
                {builtinSkills.length === 0 && skillsUnreadable.length === 0 && (
                  <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noBuiltinSkills')}</div>
                )}
              </>
            )}

            {/* My Skills tab content */}
            {skillsTab === 'myskills' && (
              <>
                {p.wsNewFileSection === '_skill_create' && (
                  <div className="px-3 pb-2 flex gap-1">
                    <input
                      value={p.wsNewFileName}
                      onChange={e => p.setWsNewFileName(e.target.value)}
                      onKeyDown={async e => {
                        if (e.key === 'Enter' && p.wsNewFileName.trim()) {
                          await api.post('/api/workspace/skill', { name: p.wsNewFileName.trim(), description: '' })
                          await p.loadWsStructured()
                          p.setWsNewFileName('')
                          p.setWsNewFileSection(null)
                        }
                        if (e.key === 'Escape') p.setWsNewFileSection(null)
                      }}
                      placeholder={t('workspace.skillNamePlaceholder')}
                      className="flex-1 px-2 py-1 border border-gray-300 rounded text-xs"
                      autoFocus
                    />
                  </div>
                )}

                {/* CUSTOM section */}
                <p className="px-3 pt-2 pb-1 text-[10px] font-semibold uppercase text-gray-400">{t('workspace.customSkillsSection')}</p>
                {customSkills.map(skill => (
                  <SkillItem
                    key={skill.slug + skill.source}
                    skill={skill}
                    badge={<span className="text-[9px] bg-green-100 text-green-700 px-1.5 py-0.5 rounded-full flex-shrink-0">{t('workspace.customBadge')}</span>}
                    expanded={p.wsExpandedSkills.has(skill.slug)}
                    toggleExpanded={() => p.toggleSkillExpanded(skill.slug)}
                    wsSelectedFile={p.wsSelectedFile}
                    openWsFile={p.openWsFile}
                    deleteWsFile={p.deleteWsFile}
                    onDelete={uninstallSkill}
                  />
                ))}
                {customSkills.length === 0 && skillsUnreadable.length === 0 && (
                  <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noCustomSkills')}</div>
                )}

                {/* IMPORTED section */}
                <p className="px-3 pt-2 pb-1 text-[10px] font-semibold uppercase text-gray-400">{t('workspace.importedSkillsSection')}</p>
                {importedSkills.map(skill => (
                  <SkillItem
                    key={skill.slug + skill.source}
                    skill={skill}
                    badge={<span className="text-[9px] bg-indigo-100 text-indigo-700 px-1.5 py-0.5 rounded-full flex-shrink-0">{getOriginDomain(skill.origin_url)}</span>}
                    expanded={p.wsExpandedSkills.has(skill.slug)}
                    toggleExpanded={() => p.toggleSkillExpanded(skill.slug)}
                    wsSelectedFile={p.wsSelectedFile}
                    openWsFile={p.openWsFile}
                    deleteWsFile={p.deleteWsFile}
                    onDelete={uninstallSkill}
                  />
                ))}
                {importedSkills.length === 0 && skillsUnreadable.length === 0 && (
                  <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noImportedSkills')}</div>
                )}
              </>
            )}
          </>
        )}
      </div>

      {/* Project Knowledge section */}
      <div className="border-b border-gray-100">
        <div className="px-3 pt-2 pb-1 flex items-center justify-between">
          <WsFoldButton open={officialOpen} onToggle={() => p.toggleWsFold(WS_FOLD.officialKnowledge)}>
            <span className="text-xs font-semibold text-gray-500 uppercase tracking-wider">{t('workspace.projectKnowledge')}</span>
          </WsFoldButton>
          <button
            onClick={() => { openSection(WS_FOLD.officialKnowledge, officialOpen); p.syncProjectKnowledge() }}
            disabled={p.wsSyncing}
            className={`text-gray-400 hover:text-indigo-600 text-[10px] leading-none ${p.wsSyncing ? 'animate-spin' : ''}`}
            title={p.wsSyncing ? t('workspace.syncing') : t('workspace.syncKnowledge')}
          >&#8635;</button>
        </div>
        <RestartNeededNotice needsRestart={p.wsSyncMeta?.needs_restart as boolean | undefined} />
        {officialOpen && (
          <>
            <p className="px-3 pb-1 text-[10px] text-gray-400 leading-tight">{t('workspace.projectKnowledgeHint')}</p>
            {p.wsSyncMeta && (
              <div className="px-3 pb-2">
                {p.wsSyncMeta.status === 'failed' && (
                  <p className="text-[10px] text-red-500 leading-tight">{t('workspace.syncFailed', { error: p.wsSyncMeta.error as string })}</p>
                )}
                <p className="text-[10px] text-gray-400 leading-tight">
                  {p.wsSyncMeta.last_ok_at
                    ? t('workspace.lastSynced', { time: new Date(p.wsSyncMeta.last_ok_at as string).toLocaleString() })
                    : t('workspace.neverSynced')}
                </p>
              </div>
            )}
            {projectKnowledgeUnreadable.map(folder => <WsReadErrorRow key={folder} folder={folder || undefined} onRetry={p.loadWsStructured} />)}
            {p.wsStructured?.project_knowledge.map(f => (
              <WsFileItem key={f.path} file={f} selected={p.wsSelectedFile === f.path} onSelect={p.openWsFile} onDelete={p.deleteWsFile} displayPrefix="knowledge/project/" />
            ))}
            {p.wsStructured && p.wsStructured.project_knowledge.length === 0 && projectKnowledgeUnreadable.length === 0 && (
              <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noProjectKnowledge')}</div>
            )}
          </>
        )}
      </div>

      {/* Local Knowledge section */}
      <div className="border-b border-gray-100">
        <div className="px-3 pt-2 pb-1 flex items-center justify-between">
          <WsFoldButton open={myKnowledgeOpen} onToggle={() => p.toggleWsFold(WS_FOLD.myKnowledge)}>
            <span className="text-xs font-semibold text-gray-500 uppercase tracking-wider">{t('workspace.localKnowledge')}</span>
          </WsFoldButton>
          <button
            onClick={() => { openSection(WS_FOLD.myKnowledge, myKnowledgeOpen); p.setWsNewFileSection(p.wsNewFileSection === 'knowledge' ? null : 'knowledge') }}
            className="text-gray-400 hover:text-indigo-600 text-sm leading-none"
            title={t('workspace.addKnowledgeFile')}
          >+</button>
        </div>
        {myKnowledgeOpen && (
          <>
            <p className="px-3 pb-2 text-[10px] text-gray-400 leading-tight">{t('workspace.localKnowledgeHint')}</p>
            {p.wsNewFileSection === 'knowledge' && (
              <div className="px-3 pb-2 flex gap-1">
                <input
                  value={p.wsNewFileName}
                  onChange={e => p.setWsNewFileName(e.target.value)}
                  onKeyDown={e => { if (e.key === 'Enter') p.createWsFile('knowledge', p.wsNewFileName); if (e.key === 'Escape') p.setWsNewFileSection(null) }}
                  placeholder="filename.md"
                  className="flex-1 px-2 py-1 border border-gray-300 rounded text-xs"
                  autoFocus
                />
              </div>
            )}
            {localKnowledgeUnreadable.map(folder => <WsReadErrorRow key={folder} folder={folder || undefined} onRetry={p.loadWsStructured} />)}
            {p.wsStructured?.local_knowledge.map(f => (
              <WsFileItem key={f.path} file={f} selected={p.wsSelectedFile === f.path} onSelect={p.openWsFile} onDelete={p.deleteWsFile} />
            ))}
            {p.wsStructured && p.wsStructured.local_knowledge.length === 0 && !p.wsNewFileSection && localKnowledgeUnreadable.length === 0 && (
              <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noLocalKnowledge')}</div>
            )}
          </>
        )}
      </div>

      <StoreFilesSection {...p} />
    </div>
  )
}
