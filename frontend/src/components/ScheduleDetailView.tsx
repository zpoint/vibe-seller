import { useTranslation } from 'react-i18next'

import type { Schedule, Store, Task } from '../types'
import { StatusBadge } from './ui'
import { AllStoresTaskList } from './AllStoresTaskList'
import { SchedulePlanPanel } from './SchedulePlanPanel'
import { PromptMarkdown } from './PromptMarkdown'
import { scheduleStatusKey, scheduleTitle, systemScheduleDescription } from '../lib/systemSchedule'
import { AttachmentChip } from './AttachmentPicker'
import { scheduleAttachmentUrl } from '../api'

/** The built-in catalog schedule (app/models/schedule_constants.py):
 *  its stored description is the server's English one-liner, so the
 *  page explains it in the user's language instead. */

interface Props {
  schedule: Schedule
  scheduleTasks: Task[]
  stores: Store[]
  selectedStore: Store | null
  showAllTasks: boolean
  hasProgressingScheduleTask: boolean
  selectTask: (task: Task) => void
  toggleSchedulePause: (id: string, isActive: boolean) => void
  triggerSchedule: (id: string) => void
  replanSchedule: (id: string) => Promise<void> | void
  /** Approve / request changes return the updated schedule. */
  onScheduleUpdated?: (s: Schedule) => void
  setEditingSchedule: (s: Schedule) => void
  deleteSchedule: (id: string) => void
  getScheduleBadge: (s: Schedule) => string
  formatDate: (s: string) => string
}

/**
 * The right-pane schedule detail view.
 *
 * Extracted from TasksView.tsx so the file stays under the 800-line
 * pre-commit cap. Layout: header → description → plan panel →
 * metadata grid → action row → runs list.
 */
export function ScheduleDetailView({
  schedule,
  scheduleTasks,
  stores,
  selectedStore,
  showAllTasks,
  hasProgressingScheduleTask,
  selectTask,
  toggleSchedulePause,
  triggerSchedule,
  replanSchedule,
  onScheduleUpdated,
  setEditingSchedule,
  deleteSchedule,
  getScheduleBadge,
  formatDate,
}: Props) {
  const { t } = useTranslation()

  // A review schedule runs while it has an APPROVED plan — also while a
  // revision is being written, awaits approval, or failed (mirrors the
  // server's fire rule). A prompt edit clears the approved plan.
  const needsPlan = schedule.plan_mode && !schedule.is_system
  const systemDescription = systemScheduleDescription(schedule, t)
  const hasApprovedPlan =
    !!schedule.plan && schedule.plan_status !== 'none'
  const notReady = needsPlan && !hasApprovedPlan
  // A disabled system schedule (the ads workspace is off) never fires.
  const offSystem = !!schedule.is_system && !schedule.is_active
  const triggerDisabled = hasProgressingScheduleTask || notReady || offSystem
  const triggerTitle = notReady
    ? t(`schedules.planStatus.${schedule.plan_status}`)
    : hasProgressingScheduleTask
      ? t('schedules.triggerRunning')
      : undefined

  return (
    <div className="flex-1 overflow-y-auto p-6">
      <div className="bg-white rounded-lg border border-gray-200 p-6 mb-4">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold">{scheduleTitle(schedule, t)}</h2>
          <div className="flex items-center gap-2">
            {needsPlan && schedule.plan_status === 'pending_approval' && (
              <span className="px-2 py-1 text-xs rounded-full font-medium bg-amber-200 text-amber-900">
                {t('schedules.planStatus.pending_approval')}
              </span>
            )}
            {schedule.is_system && (
              <span className="px-2 py-1 text-xs rounded-full font-medium bg-indigo-100 text-indigo-700">
                {t('schedules.system')}
              </span>
            )}
            <span
              className={`px-2 py-1 text-xs rounded-full font-medium ${schedule.is_active ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'}`}
            >
              {t(scheduleStatusKey(schedule))}
            </span>
          </div>
        </div>

        {schedule.source_task_id && (
          <div className="mb-3 text-xs text-gray-500" data-testid="schedule-source-task">
            {schedule.source_task_title ? (
              <>
                {t('schedules.draft.createdFrom')}{' '}
                <button
                  type="button"
                  onClick={() => selectTask({ id: schedule.source_task_id } as Task)}
                  className="font-medium text-indigo-600 hover:text-indigo-800"
                >
                  {schedule.source_task_title} →
                </button>
              </>
            ) : (
              t('schedules.draft.sourceGone')
            )}
          </div>
        )}
        {systemDescription ? (
          <div className="mb-4" data-testid="schedule-system-description">
            <PromptMarkdown text={systemDescription} />
            {schedule.last_checked_at && (
              <div className="mt-2 text-xs text-gray-500" data-testid="schedule-last-checked">
                {t('schedules.systemAdsWorkspace.lastChecked', { time: new Date(schedule.last_checked_at).toLocaleString() })}
              </div>
            )}
          </div>
        ) : schedule.description && (
          <div className="mb-4">
            <PromptMarkdown text={schedule.description} folded />
          </div>
        )}
        {!!schedule.attachments?.length && (
          <div className="mb-4" data-testid="schedule-attachments">
            <div className="text-sm font-medium text-gray-700 mb-1">{t('tasks.attachmentsLabel')}</div>
            <p className="text-xs text-gray-500 mb-2">{t('schedules.attachmentsHint')}</p>
            <div className="flex flex-wrap gap-2">
              {schedule.attachments.map(a => (
                <AttachmentChip key={a.id} name={a.file_name} href={scheduleAttachmentUrl(a.id)} testId="schedule-attachment" />
              ))}
            </div>
          </div>
        )}

        <SchedulePlanPanel
          schedule={schedule}
          onOpenTask={(id) => {
            // selectTask re-fetches by id immediately, so a stub
            // with just `id` is enough. Plan-only tasks no longer
            // appear in scheduleTasks (filtered server-side).
            selectTask({ id } as Task)
          }}
          onReplan={async (id) => {
            await replanSchedule(id)
          }}
          onUpdated={onScheduleUpdated}
        />

        <div className="grid grid-cols-2 gap-3 text-sm mb-4">
          <div>
            <span className="text-gray-500">{t('schedules.scheduleType')}:</span>
            <span className="ml-2 font-medium">{getScheduleBadge(schedule)}</span>
          </div>
          <div>
            <span className="text-gray-500">{t('schedules.timezone')}:</span>
            <span className="ml-2 font-medium">{schedule.timezone}</span>
          </div>
          {schedule.next_run && (
            <div>
              <span className="text-gray-500">{t('schedules.nextRun')}:</span>
              <span className="ml-2 font-medium">
                {new Date(schedule.next_run).toLocaleString()}
              </span>
            </div>
          )}
          <div>
            <span className="text-gray-500">{t('schedules.runs')}:</span>
            <span className="ml-2 font-medium">{schedule.child_task_count}</span>
          </div>
        </div>

        <div className="flex gap-2">
          {/* A system schedule always runs: no pause. */}
          {!schedule.is_system && (
            <button
              onClick={() => toggleSchedulePause(schedule.id, schedule.is_active)}
              className={`px-3 py-1.5 text-xs rounded font-medium ${schedule.is_active ? 'bg-amber-100 text-amber-700 hover:bg-amber-200' : 'bg-green-100 text-green-700 hover:bg-green-200'}`}
            >
              {schedule.is_active ? t('schedules.pause') : t('schedules.resume')}
            </button>
          )}
          <button
            onClick={() => triggerSchedule(schedule.id)}
            disabled={triggerDisabled}
            title={triggerTitle}
            className={`px-3 py-1.5 text-xs rounded font-medium ${triggerDisabled ? 'bg-gray-200 text-gray-400 cursor-not-allowed' : 'bg-indigo-600 text-white hover:bg-indigo-700'}`}
          >
            {t('schedules.trigger')}
          </button>
          {!schedule.is_system && (
            <>
              <button
                onClick={() => setEditingSchedule(schedule)}
                className="px-3 py-1.5 text-xs bg-gray-100 text-gray-700 rounded font-medium hover:bg-gray-200"
              >
                {t('common.edit')}
              </button>
              <button
                onClick={() => {
                  if (confirm(t('schedules.deleteConfirm')))
                    deleteSchedule(schedule.id)
                }}
                className="px-3 py-1.5 text-xs bg-red-100 text-red-700 rounded font-medium hover:bg-red-200"
              >
                {t('common.delete')}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Runs list — plan-only tasks filtered out server-side. */}
      <h3 className="text-sm font-semibold text-gray-600 mb-2">
        {t('schedules.runs')} ({schedule.child_task_count})
      </h3>
      <div className="space-y-2">
        {!schedule.store_id ? (
          <AllStoresTaskList
            scheduleTasks={scheduleTasks}
            stores={stores}
            selectedStore={selectedStore}
            showAllTasks={showAllTasks}
            selectTask={selectTask}
            formatDate={formatDate}
          />
        ) : (
          scheduleTasks.map((task) => (
            <button
              key={task.id}
              onClick={() => selectTask(task)}
              className="w-full text-left bg-white rounded-lg border border-gray-200 p-3 hover:bg-gray-50 transition-colors"
            >
              <div className="flex items-center justify-between">
                <span className="ph-sensitive font-medium text-sm truncate">{task.title}</span>
                <StatusBadge task={task} />
              </div>
              <div className="text-xs text-gray-400 mt-1">
                {formatDate(task.created_at)}
              </div>
            </button>
          ))
        )}
        {scheduleTasks.length === 0 && (
          <div className="text-sm text-gray-400 text-center py-4">
            {t('common.noData')}
          </div>
        )}
      </div>
    </div>
  )
}
