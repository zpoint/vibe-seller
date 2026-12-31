import { useTranslation } from 'react-i18next'
import { useScheduleAttention } from '../hooks/useScheduleAttention'
import { useTaskAttention } from '../hooks/useTaskAttention'
import { useIntegrationAttention, useMcpAttention } from '../hooks/useIntegrationAttention'
import { useAdsAttention } from '../hooks/useAdsAttention'
import type { PlanApprovalItem, PlannerQuestionItem, Schedule, WaitingTaskItem } from '../types'

interface Props {
  /** Reloads of the schedule list re-check what waits for the user. */
  schedules: Schedule[]
  /** Open a task waiting for the user (a reply, or its plan to review). */
  onOpenTask: (item: WaitingTaskItem) => void
  /** Open the planning task that asked a question. */
  onOpenQuestion: (item: PlannerQuestionItem) => void
  /** Open the given schedule's detail view (its plan to approve). */
  onOpenApproval: (item: PlanApprovalItem) => void
  /** Open Settings → Integrations at *key*'s row (to sign in again). */
  onOpenIntegrations: (key: string) => void
  /** Open Settings → Integrations at the custom MCP servers. */
  onOpenCustomMcp: () => void
  /** Open the Amazon Ads panel with *storeId*'s authorization started. */
  onOpenAdsRenewal: (storeId: string) => void
}

const BAR =
  'w-full shrink-0 px-4 py-2 bg-amber-400 hover:bg-amber-500 text-amber-950 text-sm font-semibold flex items-center justify-center gap-2 text-center'

/**
 * ONE full-width bar at the very top of the app for what waits on the
 * user — never a stack of them. A store's Amazon Ads authorization comes
 * first (the owner's call): once it lapses the store's ad work falls back
 * to the browser, and only an admin can renew it. Then answering comes
 * before approving: a question holds work that has already started and
 * stops for good at its deadline, while a plan to approve only holds
 * future runs. So the bar shows, in this order, the first kind that has
 * anything:
 *
 *   0. stores whose Amazon Ads authorization lapsed (expired or
 *      revoked), then stores whose authorization ends within two months
 *      — admins only (GET /api/ads/attention);
 *   1. tasks waiting for the user's reply — a question or any other
 *      wait only a reply ends (GET /api/tasks/attention);
 *   2. review schedules whose planner asked a question;
 *   3. plan-mode tasks whose plan waits for review (same endpoint);
 *   4. schedule plans waiting for approval;
 *   5. a signed-in workplace platform (WeCom, Feishu…) whose
 *      authorization expired — admins only; a platform
 *      never signed in is not here (GET /api/integrations/cli/attention);
 *   6. custom MCP servers whose authorization expired — admins only.
 *
 * It opens the oldest item of its kind; once the last one is handled,
 * the next kind takes its place. Hidden when nothing waits.
 */
export function AttentionBanner({ schedules, onOpenTask, onOpenQuestion, onOpenApproval, onOpenIntegrations, onOpenCustomMcp, onOpenAdsRenewal }: Props) {
  const { t } = useTranslation()
  const ads = useAdsAttention()
  const { approvals, questions } = useScheduleAttention(schedules)
  const tasks = useTaskAttention()
  const platforms = useIntegrationAttention()
  const mcpServers = useMcpAttention()
  const waiting = tasks.filter(item => item.kind !== 'plan')
  const plans = tasks.filter(item => item.kind === 'plan')
  const renewals = ads.admin ? ads.items : []
  const lapsed = renewals.filter(item => item.state !== 'expiring')
  const expiring = renewals.filter(item => item.state === 'expiring')
  if (lapsed.length > 0 || expiring.length > 0) {
    const first = lapsed[0] ?? expiring[0]
    const text = lapsed.length > 1
      ? t('adsBanner.lapsedMany', { count: lapsed.length })
      : lapsed.length === 1
        ? t(`adsBanner.${lapsed[0].state}`, { name: lapsed[0].name })
        : expiring.length > 1
          ? t('adsBanner.expiringMany', { count: expiring.length })
          : t('adsBanner.expiring', { name: first.name, count: first.days_left ?? 0 })
    return (
      <button type="button" onClick={() => onOpenAdsRenewal(first.store_id)} className={BAR} data-testid="ads-renewal-banner">
        <span>{text}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('adsBanner.action')}</span>
      </button>
    )
  }
  if (waiting.length > 0) {
    return (
      <button type="button" onClick={() => onOpenTask(waiting[0])} className={BAR} data-testid="waiting-task-banner">
        <span>{t('waitingTaskBanner.message', { count: waiting.length })}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('waitingTaskBanner.action')}</span>
      </button>
    )
  }
  if (questions.length > 0) {
    return (
      <button type="button" onClick={() => onOpenQuestion(questions[0])} className={BAR} data-testid="planner-question-banner">
        <span>{t('planApprovalBanner.question', { count: questions.length })}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('planApprovalBanner.answer')}</span>
      </button>
    )
  }
  if (plans.length > 0) {
    return (
      <button type="button" onClick={() => onOpenTask(plans[0])} className={BAR} data-testid="task-plan-banner">
        <span>{t('waitingTaskBanner.plan', { count: plans.length })}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('waitingTaskBanner.review')}</span>
      </button>
    )
  }
  if (approvals.length > 0) {
    return (
      <button type="button" onClick={() => onOpenApproval(approvals[0])} className={BAR} data-testid="plan-approval-banner">
        <span>{t('planApprovalBanner.message', { count: approvals.length })}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('planApprovalBanner.action')}</span>
      </button>
    )
  }
  if (platforms.length > 0) {
    const name = t(`integrations.cli.platform.${platforms[0].key}`, { defaultValue: platforms[0].title })
    return (
      <button type="button" onClick={() => onOpenIntegrations(platforms[0].key)} className={BAR} data-testid="integration-expired-banner">
        <span>{t('integrationBanner.message', { name, count: platforms.length })}</span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('integrationBanner.action')}</span>
      </button>
    )
  }
  if (mcpServers.length > 0) {
    return (
      <button type="button" onClick={onOpenCustomMcp} className={BAR} data-testid="mcp-expired-banner">
        <span>
          {mcpServers.length > 1
            ? t('integrationBanner.mcpMany', { count: mcpServers.length })
            : t('integrationBanner.mcpOne', { name: mcpServers[0].title })}
        </span>
        <span aria-hidden="true">→</span>
        <span className="underline underline-offset-2">{t('integrationBanner.action')}</span>
      </button>
    )
  }
  return null
}
