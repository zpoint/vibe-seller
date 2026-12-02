import { api } from '../api'
import { LONG_TIMEOUT_MS } from '../lib/requestDeadline'
import { fileKind, isRawKind } from '../lib/fileKind'
import { sendEvent } from '../lib/telemetry'
import { FrontendEvent } from '../lib/telemetryEvents'

export type WsSaveVia = 'button' | 'shortcut'

export function wsFileArea(path: string): string {
  const top = path.split('/')[0]
  if (top === 'knowledge') return 'knowledge'
  if (top === 'stores') return 'store'
  if (top === '.claude') return 'skill'
  return 'other'
}

interface WsFileDeps {
  t: (key: string, opts?: Record<string, unknown>) => string
  wsSelectedFile: string | null
  wsEditorContent: string
  wsSaving: boolean
  setWsSelectedFile: (v: string | null) => void
  setWsFileContent: (v: string) => void
  setWsEditorContent: (v: string) => void
  setWsEditorDirty: (v: boolean) => void
  setWsShowHistory: (v: boolean) => void
  setWsPreviewCommit: (v: string | null) => void
  setWsPreviewContent: (v: string) => void
  setWsSaving: (v: boolean) => void
  setWsSyncing: (v: boolean) => void
  setWsSyncMeta: (v: Record<string, unknown> | null) => void
  setWsSkillsSyncing: (v: boolean) => void
  setWsFileHistory: (v: Array<{ sha: string; message: string; date: string; author: string }>) => void
  setWsNewFileName: (v: string) => void
  setWsNewFileSection: (v: string | null) => void
  setWsFileTooLarge: (v: number | null) => void
  loadWsStructured: () => Promise<void>
}

/** Workspace file CRUD/history/sync handlers (state stays in App). */
export function useWsFiles(d: WsFileDeps) {
  const clearSelection = (path: string | null, content = '') => {
    d.setWsSelectedFile(path); d.setWsFileContent(content); d.setWsEditorContent(content); d.setWsEditorDirty(false); d.setWsShowHistory(false); d.setWsPreviewCommit(null); d.setWsFileTooLarge(null)
  }
  const openWsFile = async (path: string) => {
    try {
      /* Size first: a file over the preview limit is offered for
         download only — its content is never fetched. */
      const meta = await api.get(`/api/workspace/file/meta?path=${encodeURIComponent(path)}`) as { limit?: number; previewable?: boolean }
      if (meta.previewable === false) { clearSelection(path); d.setWsFileTooLarge(meta.limit ?? 0); return }
      /* raw kinds (xlsx/pdf/image/zip): viewers fetch /file/raw themselves */
      if (isRawKind(fileKind(path))) { clearSelection(path); return }
      const data = await api.get(`/api/workspace/file?path=${encodeURIComponent(path)}`)
      clearSelection(path, data.content)
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      clearSelection(path)
      alert(`Failed to load file: ${msg}`)
    }
  }
  // Click handlers below catch and SAY what failed: an uncaught rejection
  // is silent to the user and goes to exception telemetry instead.
  const failed = (key: string, err: unknown) => alert(d.t(key, { error: err instanceof Error ? err.message : String(err) }))
  const saveWsFile = async (via: WsSaveVia = 'button') => { if (!d.wsSelectedFile || d.wsSaving) return; d.setWsSaving(true); try { await api.put(`/api/workspace/file?path=${encodeURIComponent(d.wsSelectedFile)}`, { content: d.wsEditorContent }); sendEvent(FrontendEvent.KNOWLEDGE_FILE_SAVED, { via, area: wsFileArea(d.wsSelectedFile) }); d.setWsFileContent(d.wsEditorContent); d.setWsEditorDirty(false); await d.loadWsStructured() } catch (err) { failed('workspace.saveFailed', err) } finally { d.setWsSaving(false) } }
  const syncProjectKnowledge = async () => { d.setWsSyncing(true); try { await api.post('/api/sync/knowledge/run', undefined, { timeoutMs: LONG_TIMEOUT_MS }); await d.loadWsStructured(); try { const s = await api.get('/api/sync/status') as { jobs?: Array<Record<string, unknown>> }; d.setWsSyncMeta(s.jobs?.find(j => j.name === 'knowledge') ?? null) } catch { /* ignore */ } } catch { /* ignore */ }; d.setWsSyncing(false) }
  const syncBuiltinSkills = async () => { d.setWsSkillsSyncing(true); try { await api.post('/api/sync/skills/run', undefined, { timeoutMs: LONG_TIMEOUT_MS }); await d.loadWsStructured() } catch { /* ignore */ }; d.setWsSkillsSyncing(false) }
  const loadFileHistory = async (path: string) => { try { const data = await api.get(`/api/workspace/file/history?path=${encodeURIComponent(path)}`) as { commits: Array<{sha: string, message: string, date: string, author: string}> }; d.setWsFileHistory(data.commits || []) } catch { d.setWsFileHistory([]) } }
  const previewVersion = async (path: string, sha: string) => { try { const data = await api.get(`/api/workspace/file/version?path=${encodeURIComponent(path)}&commit=${encodeURIComponent(sha)}`) as { content: string }; d.setWsPreviewCommit(sha); d.setWsPreviewContent(data.content) } catch { /* ignore */ } }
  const resetFileToVersion = async (path: string, sha: string) => { if (!confirm(d.t('workspace.resetConfirm', { sha }))) return; try { await api.post('/api/workspace/file/reset', { path, commit: sha }); d.setWsPreviewCommit(null); d.setWsPreviewContent(''); await openWsFile(path); await loadFileHistory(path) } catch { /* ignore */ } }
  const createWsFile = async (section: string, fileName: string) => { if (!fileName.trim()) return; const name = fileName.trim().endsWith('.md') ? fileName.trim() : fileName.trim() + '.md'; const path = section === 'knowledge' ? `knowledge/${name}` : `${section}/${name}`; try { await api.put(`/api/workspace/file?path=${encodeURIComponent(path)}`, { content: `# ${name.replace('.md', '')}\n\n` }); sendEvent(FrontendEvent.KNOWLEDGE_FILE_CREATED, { area: wsFileArea(path) }); await d.loadWsStructured() } catch (err) { failed('workspace.createFailed', err); return } await openWsFile(path); d.setWsNewFileName(''); d.setWsNewFileSection(null) }
  const deleteWsFile = async (path: string) => { try { await api.del(`/api/workspace/file?path=${encodeURIComponent(path)}`); if (d.wsSelectedFile === path) { d.setWsSelectedFile(null); d.setWsFileContent(''); d.setWsEditorContent(''); d.setWsEditorDirty(false) }; await d.loadWsStructured() } catch (err) { failed('workspace.deleteFailed', err) } }

  return { openWsFile, saveWsFile, syncProjectKnowledge, syncBuiltinSkills, loadFileHistory, previewVersion, resetFileToVersion, createWsFile, deleteWsFile }
}
