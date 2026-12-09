/**
 * Schedule attachments: the create and edit forms take files like the
 * new-task form; each new file is staged first and the schedule is saved
 * with the staged ids, so a failed upload saves nothing. A plain create
 * sends what it always sent. The detail page lists the files, and the
 * built-in catalog schedule explains itself in the user's language.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import i18next from 'i18next'
import { I18nextProvider } from 'react-i18next'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import { EditScheduleModal } from '../components/EditScheduleModal'
import { ScheduleDetailView } from '../components/ScheduleDetailView'
import { ScheduleList } from '../components/ScheduleList'
import { api, stageScheduleAttachment } from '../api'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule } from '../test/factories'
import zhTranslation from '../i18n/locales/zh/translation.json'
import type { Schedule } from '../types'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  stageScheduleAttachment: vi.fn(),
  stagedScheduleFileUrl: (id: string) => `/staged/${id}`,
  scheduleAttachmentUrl: (id: string) => `/saved/${id}`,
}))
vi.mock('../lib/telemetry', () => ({ sendEvent: vi.fn() }))

const mockGet = api.get as ReturnType<typeof vi.fn>
const mockPost = api.post as ReturnType<typeof vi.fn>
const mockPut = api.put as ReturnType<typeof vi.fn>
const mockStage = stageScheduleAttachment as ReturnType<typeof vi.fn>
const STAGED = 'a'.repeat(32)

beforeEach(() => {
  mockGet.mockReset().mockResolvedValue({})
  mockPost.mockReset().mockResolvedValue(makeSchedule())
  mockPut.mockReset().mockResolvedValue(makeSchedule())
  mockStage.mockReset().mockResolvedValue({ id: STAGED, file_name: 'sku.csv', file_type: 'text/csv', file_size: 3 })
})

const wrap = (ui: React.ReactNode, i18n = i18nTestInstance) =>
  render(<I18nextProvider i18n={i18n}>{ui}</I18nextProvider>)

function pick(container: HTMLElement, name = 'sku.csv') {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement
  fireEvent.change(input, { target: { files: [new File(['a,b'], name, { type: 'text/csv' })] } })
}

const createForm = () =>
  wrap(<CreateScheduleModal storeId="store-a" storeName="acme" onClose={() => {}} onCreated={() => {}} />)

function typePrompt() {
  fireEvent.change(screen.getByLabelText('What should run each time'), { target: { value: 'Check stock' } })
}

describe('create', () => {
  it('a plain create sends what it always sent, with no files', async () => {
    createForm()
    typePrompt()
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockStage).not.toHaveBeenCalled()
    const [url, body] = mockPost.mock.calls[0]
    expect(url).toBe('/api/schedules')
    expect(Object.keys(body).sort()).toEqual([
      'attachment_ids', 'description', 'interval_value', 'plan_mode', 'schedule_day',
      'schedule_time', 'schedule_type', 'store_id', 'timezone',
    ])
    expect(body).toMatchObject({ store_id: 'store-a', description: 'Check stock', attachment_ids: [] })
  })

  it('a new file is staged first and attached in the create', async () => {
    const { container } = createForm()
    typePrompt()
    pick(container)
    expect(screen.getByText('sku.csv')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockStage).toHaveBeenCalledTimes(1)
    expect((mockStage.mock.calls[0][0] as File).name).toBe('sku.csv')
    expect(mockStage.mock.invocationCallOrder[0]).toBeLessThan(mockPost.mock.invocationCallOrder[0])
    expect(mockPost.mock.calls[0][1].attachment_ids).toEqual([STAGED])
  })

  it('a file that fails to upload saves nothing and says so', async () => {
    mockStage.mockRejectedValueOnce(new Error('upload failed (413)'))
    const { container } = createForm()
    typePrompt()
    pick(container)
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(screen.getByTestId('schedule-save-error')).toBeTruthy())
    expect(mockPost).not.toHaveBeenCalled()
    expect(screen.getByTestId('schedule-save-error').textContent).toMatch(/could not be uploaded/)
  })
})

const SAVED = [
  { id: 'att-1', file_name: 'sku.csv', file_type: 'text/csv', file_size: 3 },
  { id: 'att-2', file_name: 'old.txt', file_type: 'text/plain', file_size: 4 },
]

describe('edit', () => {
  const editForm = (schedule: Schedule) =>
    wrap(<EditScheduleModal schedule={schedule} onClose={() => {}} onUpdated={() => {}} />)

  it('an edit that does not touch the files sends no file fields', async () => {
    editForm(makeSchedule({ description: 'Check stock', attachments: SAVED }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(mockPut).toHaveBeenCalled())
    const body = mockPut.mock.calls[0][1]
    expect(body).not.toHaveProperty('attachment_ids')
    expect(body).not.toHaveProperty('remove_attachment_ids')
  })

  it('lists the saved files and removes or adds them on save', async () => {
    const { container } = editForm(makeSchedule({ id: 's-1', description: 'Check stock', attachments: SAVED }))
    const saved = screen.getAllByTestId('schedule-attachment-saved')
    expect(saved.map(c => c.querySelector('a')?.getAttribute('href'))).toEqual(['/saved/att-1', '/saved/att-2'])
    fireEvent.click(saved[1].querySelector('button')!)
    expect(screen.getAllByTestId('schedule-attachment-saved')).toHaveLength(1)
    pick(container, 'new.csv')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(mockPut).toHaveBeenCalled())
    const [url, body] = mockPut.mock.calls[0]
    expect(url).toBe('/api/schedules/s-1')
    expect(body.attachment_ids).toEqual([STAGED])
    expect(body.remove_attachment_ids).toEqual(['att-2'])
  })

  it('a failed upload stops the save', async () => {
    mockStage.mockRejectedValueOnce(new Error('upload failed (500)'))
    const { container } = editForm(makeSchedule({ description: 'Check stock' }))
    pick(container)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByTestId('schedule-attachment-error')).toBeTruthy())
    expect(mockPut).not.toHaveBeenCalled()
  })
})

function detail(schedule: Schedule, i18n = i18nTestInstance) {
  const fn = vi.fn()
  return wrap(
    <ScheduleDetailView
      schedule={schedule} scheduleTasks={[]} stores={[]} selectedStore={null}
      showAllTasks hasProgressingScheduleTask={false} selectTask={fn}
      toggleSchedulePause={fn} triggerSchedule={fn} replanSchedule={fn}
      setEditingSchedule={fn} deleteSchedule={fn} getScheduleBadge={() => ''}
      formatDate={s => s}
    />,
    i18n,
  )
}

describe('detail', () => {
  it('lists the files with download links', () => {
    detail(makeSchedule({ attachments: SAVED }))
    const chips = screen.getAllByTestId('schedule-attachment')
    expect(chips.map(c => c.querySelector('a')?.getAttribute('href'))).toEqual(['/saved/att-1', '/saved/att-2'])
    expect(chips.some(c => c.querySelector('button'))).toBe(false)
  })

  it('shows no files section without files', () => {
    detail(makeSchedule({ attachments: [] }))
    expect(screen.queryByTestId('schedule-attachments')).toBeNull()
  })

  it('the catalog schedule explains itself in the user language, not the stored English', async () => {
    const raw = 'Regenerate knowledge catalogs in two phases: L2 (global knowledge/) then L3 (per-store).'
    const zh = i18next.createInstance()
    await zh.init({ lng: 'zh', resources: { zh: { translation: zhTranslation } } })
    detail(makeSchedule({ id: '_catalog_sync', is_system: true, title: 'Update Knowledge Catalogs', description: raw }), zh)
    const box = screen.getByTestId('schedule-system-description')
    expect(box.textContent).toContain(zhTranslation.schedules.systemCatalog.description.split('\n')[0])
    expect(box.querySelectorAll('li').length).toBeGreaterThan(0)
    expect(screen.queryByText(/Regenerate knowledge catalogs/)).toBeNull()
    expect(screen.getByRole('heading', { level: 2 }).textContent).toBe(zhTranslation.schedules.systemCatalog.title)
  })

  it('an ordinary schedule still shows its own instruction', () => {
    detail(makeSchedule({ description: 'Check stock daily' }))
    expect(screen.queryByTestId('schedule-system-description')).toBeNull()
    expect(screen.getByText('Check stock daily')).toBeTruthy()
  })

  it('the schedule list names the catalog schedule in the user language', async () => {
    const zh = i18next.createInstance()
    await zh.init({ lng: 'zh', resources: { zh: { translation: zhTranslation } } })
    render(
      <I18nextProvider i18n={zh}>
        <ScheduleList
          schedules={[
            makeSchedule({ id: '_catalog_sync', is_system: true, title: 'Update Knowledge Catalogs' }),
            makeSchedule({ id: 'mine', title: 'Daily stock check' }),
          ]}
          selectedSchedule={null}
          showAllTasks
          selectedStore={null}
          selectSchedule={vi.fn()}
          setShowCreateSchedule={vi.fn()}
          getScheduleBadge={() => ''}
        />
      </I18nextProvider>,
    )
    expect(screen.getByText(zhTranslation.schedules.systemCatalog.title)).toBeTruthy()
    expect(screen.queryByText('Update Knowledge Catalogs')).toBeNull()
    expect(screen.getByText('Daily stock check')).toBeTruthy()
  })

  it('the execution mode comes last, below the attachments, in both forms', () => {
    const below = () => {
      const files = screen.getByTestId('schedule-attachments-field')
      const mode = screen.getByTestId('schedule-review-plan')
      return !!(files.compareDocumentPosition(mode) & Node.DOCUMENT_POSITION_FOLLOWING)
    }
    const { unmount } = createForm()
    expect(below()).toBe(true)
    unmount()
    wrap(<EditScheduleModal schedule={makeSchedule()} onClose={() => {}} onUpdated={() => {}} />)
    expect(below()).toBe(true)
  })
})
