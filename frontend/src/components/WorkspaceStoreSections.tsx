import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { DocsIconButton } from './ui/DocsHelpLink'
import { WsFileItem } from './ui'
import type { WsStoreProfile, WsStructured } from '../types'
import { unreadableUnder } from '../lib/wsReadErrors'
import type { WsFolders } from '../hooks/useWsFolders'
import { WS_FOLD, isWsOpen } from '../lib/wsFold'

interface StoreSectionsProps {
  wsStructured: WsStructured | null
  wsSelectedFile: string | null
  wsFoldToggles: Set<string>
  toggleWsFold: (key: string) => void
  openWsFile: (path: string) => void
  deleteWsFile: (path: string) => void
  wsNewFileName: string
  setWsNewFileName: (v: string) => void
  wsNewFileSection: string | null
  setWsNewFileSection: (v: string | null) => void
  createWsFile: (section: string, fileName: string) => void
  /** Run-data folders, fetched one folder at a time on expand. */
  wsFolders: WsFolders
  loadWsStructured: () => void
}

/** The one message for a part of the page that could not be read:
 *  shown in place of that part, with a Retry. ``folder`` names the
 *  folder (relative to the section) when it is not the section itself
 *  — an unreadable folder has no row of its own to point at. */
export function WsReadErrorRow(p: { folder?: string; onRetry: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="px-3 py-1 flex items-center gap-1.5 text-xs text-gray-500">
      {p.folder && (
        <>
          <span className="mr-0.5 opacity-60">&#128193;</span>
          <span className="truncate" title={p.folder}>{p.folder}/</span>
        </>
      )}
      <span className="text-[10px] text-red-500 flex-shrink-0">{t('workspace.folderLoadFailed')}</span>
      <button
        onClick={p.onRetry}
        className="text-[10px] text-gray-400 hover:text-indigo-600 flex-shrink-0"
      >
        {t('tasks.retry')}
      </button>
    </div>
  )
}

/** A section title that folds its section: the sidebar's ▶ chevron,
 *  turned when open. */
export function WsFoldButton(p: {
  open: boolean
  onToggle: () => void
  className?: string
  children: ReactNode
}) {
  return (
    <button
      onClick={p.onToggle}
      aria-expanded={p.open}
      className={`flex items-center gap-1.5 text-left ${p.className ?? ''}`}
    >
      <span aria-hidden className={`text-[10px] text-gray-400 transition-transform ${p.open ? 'rotate-90' : ''}`}>&#9654;</span>
      {p.children}
    </button>
  )
}

/** One folder's files, fetched when the row is shown (the folder is
 *  expanded) and refetched after the listing reloads. A failure or a
 *  timeout shows the row's message with a Retry; a vanished folder is
 *  handled by the hook (one silent reload of the listing). */
function FolderFiles(p: {
  path: string
  wsSelectedFile: string | null
  openWsFile: (path: string) => void
  deleteWsFile: (path: string) => void
  folders: WsFolders
}) {
  const { t } = useTranslation()
  const { path, folders } = p
  const view = folders.viewFolder(path)
  const { needsLoad } = view
  const { loadFolder, generation } = folders
  useEffect(() => {
    if (needsLoad) loadFolder(path, generation)
  }, [needsLoad, path, generation, loadFolder])
  if (view.failed) {
    return <WsReadErrorRow onRetry={() => folders.retryFolder(path)} />
  }
  if (view.files === undefined) {
    return <div className="px-3 py-1 text-[10px] text-gray-300">{t('common.loading')}</div>
  }
  return (
    <>
      {view.files.map(f => (
        <WsFileItem key={f.path} file={f} selected={p.wsSelectedFile === f.path} onSelect={p.openWsFile} onDelete={p.deleteWsFile} />
      ))}
    </>
  )
}

/** A store's run data: one collapsible row per folder (folder name
 *  and file count from the listing), newest-named first. A folder's
 *  files load only when it is expanded. Loose files directly under the
 *  store's run-data root load when the run data is expanded. */
function StoreDataFolders(p: {
  store: WsStoreProfile
  wsSelectedFile: string | null
  wsFoldToggles: Set<string>
  toggleWsFold: (key: string) => void
  openWsFile: (path: string) => void
  deleteWsFile: (path: string) => void
  folders: WsFolders
}) {
  const rootPath = p.store.data_path
  const folders = [...p.store.data_folders].sort((a, b) => b.folder.localeCompare(a.folder))
  return (
    <>
      {p.store.data_root_file_count > 0 && (
        <FolderFiles
          path={rootPath}
          wsSelectedFile={p.wsSelectedFile}
          openWsFile={p.openWsFile}
          deleteWsFile={p.deleteWsFile}
          folders={p.folders}
        />
      )}
      {folders.map(({ folder, file_count }) => {
        const key = WS_FOLD.dataFolder(p.store.slug, folder)
        const open = isWsOpen(p.wsFoldToggles, key)
        return (
          <div key={key}>
            <button
              onClick={() => p.toggleWsFold(key)}
              className="w-full text-left px-3 py-1 flex items-center gap-1.5 hover:bg-gray-50 text-xs text-gray-500"
            >
              <span className={`text-[9px] text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}>&#9654;</span>
              <span className="mr-0.5 opacity-60">&#128193;</span>
              <span className="truncate">{folder}/</span>
              <span className="text-[10px] text-gray-400 ml-auto flex-shrink-0">{file_count}</span>
            </button>
            {open && (
              <div className="ml-3">
                <FolderFiles
                  path={`${rootPath}/${folder}`}
                  wsSelectedFile={p.wsSelectedFile}
                  openWsFile={p.openWsFile}
                  deleteWsFile={p.deleteWsFile}
                  folders={p.folders}
                />
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}

/** One group per store, straight from the API: knowledge files plus
 *  (when present) the store's run data under a foldable 任务文件 row.
 *  Stores open by default; their run data starts folded.
 *  The backend joins both trees by slug — no combining here. */
export function StoreFilesSection(p: StoreSectionsProps) {
  const { t } = useTranslation()
  const profiles = p.wsStructured?.store_profiles ?? []
  const errors = p.wsStructured?.errors
  const rootUnreadable = (errors ?? []).some(e => e.path === 'stores' || e.path === 'store-data')
  const sectionOpen = isWsOpen(p.wsFoldToggles, WS_FOLD.storeKnowledge)
  return (
    <div>
      <div className="px-3 pt-2 pb-1 flex items-center gap-1">
        <WsFoldButton open={sectionOpen} onToggle={() => p.toggleWsFold(WS_FOLD.storeKnowledge)}>
          <span className="text-xs font-semibold text-gray-500 uppercase tracking-wider">{t('workspace.files')}</span>
        </WsFoldButton>
        <DocsIconButton topic="knowledgePage" />
      </div>
      {sectionOpen && (
        <>
        <p className="px-3 pb-2 text-[10px] text-gray-400 leading-tight">{t('workspace.storeFilesHint')}</p>
        {rootUnreadable && <WsReadErrorRow onRetry={p.loadWsStructured} />}
        {profiles.map(store => {
          const storeUnreadable = unreadableUnder(errors, store.path)
          const dataUnreadable = unreadableUnder(errors, store.data_path)
          const hasData = store.data_folders.length > 0 || store.data_root_file_count > 0
          const storeOpen = isWsOpen(p.wsFoldToggles, WS_FOLD.store(store.slug))
          const dataKey = WS_FOLD.storeData(store.slug)
          const dataOpen = isWsOpen(p.wsFoldToggles, dataKey)
          return (
            <div key={store.slug} className="border-b border-gray-50">
              <button
                onClick={() => p.toggleWsFold(WS_FOLD.store(store.slug))}
                aria-expanded={storeOpen}
                className="w-full text-left px-3 py-1.5 flex items-center gap-2 hover:bg-gray-50 text-sm"
              >
                <span className={`text-[10px] text-gray-400 transition-transform ${storeOpen ? 'rotate-90' : ''}`}>&#9654;</span>
                <span className="font-medium text-gray-700 text-xs">{store.slug}</span>
                {store.has_content && <span className="w-1.5 h-1.5 rounded-full bg-indigo-400 flex-shrink-0" title={t('workspace.hasContent')} />}
                <span className="text-[10px] text-gray-400 ml-auto">{store.file_count + store.data_file_count}</span>
              </button>
              {storeOpen && (
                <div className="ml-3">
                  <div className="flex items-center px-3 py-0.5">
                    <button
                      onClick={() => p.setWsNewFileSection(p.wsNewFileSection === store.path ? null : store.path)}
                      className="text-[10px] text-gray-400 hover:text-indigo-600"
                    >+ {t('workspace.newFile')}</button>
                  </div>
                  {p.wsNewFileSection === store.path && (
                    <div className="px-3 pb-1 flex gap-1">
                      <input
                        value={p.wsNewFileName}
                        onChange={e => p.setWsNewFileName(e.target.value)}
                        onKeyDown={e => { if (e.key === 'Enter') p.createWsFile(store.path, p.wsNewFileName); if (e.key === 'Escape') p.setWsNewFileSection(null) }}
                        placeholder="filename.md"
                        className="flex-1 px-2 py-0.5 border border-gray-300 rounded text-xs"
                        autoFocus
                      />
                    </div>
                  )}
                  {storeUnreadable.map(folder => (
                    <WsReadErrorRow key={folder} folder={folder || undefined} onRetry={p.loadWsStructured} />
                  ))}
                  {store.files.map(f => (
                    <WsFileItem key={f.path} file={f} selected={p.wsSelectedFile === f.path} onSelect={p.openWsFile} onDelete={p.deleteWsFile} />
                  ))}
                  {store.files.length === 0 && store.data_file_count === 0 && storeUnreadable.length === 0 && dataUnreadable.length === 0 && (
                    <div className="px-4 py-1 text-[10px] text-gray-400 italic">{t('common.noData')}</div>
                  )}
                  {(hasData || dataUnreadable.length > 0) && (
                    <>
                      <div className="px-3 pt-1.5 pb-0.5" title={t('workspace.storeDataHint')}>
                        <WsFoldButton open={dataOpen} onToggle={() => p.toggleWsFold(dataKey)} className="w-full">
                          <span className="text-[10px] font-semibold text-gray-400 uppercase tracking-wider">{t('workspace.storeData')}</span>
                          <span className="flex-1 border-t border-gray-100" />
                        </WsFoldButton>
                      </div>
                      {dataOpen && (
                        <>
                          {dataUnreadable.map(folder => (
                            <WsReadErrorRow key={folder} folder={folder || undefined} onRetry={p.loadWsStructured} />
                          ))}
                          <StoreDataFolders
                            store={store}
                            wsSelectedFile={p.wsSelectedFile}
                            wsFoldToggles={p.wsFoldToggles}
                            toggleWsFold={p.toggleWsFold}
                            openWsFile={p.openWsFile}
                            deleteWsFile={p.deleteWsFile}
                            folders={p.wsFolders}
                          />
                        </>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          )
        })}
        {p.wsStructured && profiles.length === 0 && !rootUnreadable && (
          <div className="px-4 py-2 text-xs text-gray-400 italic">{t('workspace.noStoresInWorkspace')}</div>
        )}
        </>
      )}
    </div>
  )
}
