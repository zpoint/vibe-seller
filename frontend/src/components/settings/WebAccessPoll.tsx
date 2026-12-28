import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import {
  SETTINGS_CHANGED_EVENT,
  type SettingsChangedDetail,
} from '../../lib/settingsChanged'

// Settings → Remote Control: a one-time interest poll for remote web
// access. The feature does not exist; the answer is kept per user
// account on the server (app/routers/web_access_poll.py) and the card
// never comes back once answered. A complete choice ("don't want", or
// "want" plus willing/not willing to pay) starts a short countdown that
// submits by itself; choosing "want" first shows the second question
// and waits for it. Leaving the page or the settings tab sends whatever
// was chosen so far (a same-origin beacon survives a closed tab; the
// server accepts the first answer only).
const URL = '/api/web-access-poll'
export const COUNTDOWN_SECONDS = 6
export const THANKS_MS = 4000

type Answer = { wants: boolean; pay: boolean | null }

const CHOICE =
  'px-3 py-1.5 text-sm border rounded-lg transition-all'
const CHOICE_OFF =
  'bg-white border-gray-200 text-gray-600 hover:bg-indigo-50 hover:border-indigo-300 hover:text-indigo-600'
const CHOICE_ON =
  'bg-indigo-50 border-indigo-400 text-indigo-700 font-medium shadow-sm'

/** Send without waiting for a response: a tab close or a settings-tab
 *  switch has no time for api.post. Same-origin sendBeacon carries the
 *  login cookie; fetch+keepalive is the fallback. */
function flushAnswer(answer: Answer) {
  const body = JSON.stringify(answer)
  try {
    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
      const blob = new Blob([body], { type: 'application/json' })
      if (navigator.sendBeacon(URL, blob)) return
    }
  } catch { /* fall through to fetch */ }
  try {
    void fetch(URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body,
      credentials: 'include',
      keepalive: true,
    })
  } catch { /* best effort: the server accepts the first answer only */ }
}

export function WebAccessPoll() {
  const { t } = useTranslation()
  const [eligible, setEligible] = useState(false)
  const [wants, setWants] = useState<boolean | null>(null)
  const [pay, setPay] = useState<boolean | null>(null)
  const [seconds, setSeconds] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState(false)
  const [failed, setFailed] = useState(false)

  const pendingRef = useRef<Answer | null>(null)
  const confirmedRef = useRef(false)
  const flushedRef = useRef(false)
  const submittingRef = useRef(false)

  /** Telemetry is off: the poll is hidden and a pending answer is
   *  dropped without sending — the same server gate hides it on the
   *  next request. */
  const hideAndForget = useCallback(() => {
    pendingRef.current = null
    setSeconds(null)
    setDone(false)
    setFailed(false)
    setWants(null)
    setPay(null)
    setEligible(false)
  }, [])

  useEffect(() => {
    let cancelled = false
    api.get(URL)
      .then((res: { eligible?: boolean }) => {
        if (!cancelled) setEligible(Boolean(res?.eligible))
      })
      .catch(() => { /* hidden when the server cannot tell */ })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    const onSettingsChanged = (e: Event) => {
      const detail = (e as CustomEvent<SettingsChangedDetail>).detail
      if (detail?.key !== 'telemetry_enabled') return
      if (detail.value === 'false') {
        // Switched off in another tab while the card was open or
        // counting down: hide it at once, cancel the countdown, and
        // send nothing.
        hideAndForget()
        return
      }
      api.get(URL)
        .then((res: { eligible?: boolean }) =>
          setEligible(Boolean(res?.eligible)))
        .catch(() => { /* hidden when the server cannot tell */ })
    }
    window.addEventListener(SETTINGS_CHANGED_EVENT, onSettingsChanged)
    return () =>
      window.removeEventListener(SETTINGS_CHANGED_EVENT, onSettingsChanged)
  }, [hideAndForget])

  useEffect(() => {
    if (seconds === null || seconds <= 0) return
    const timer = setTimeout(
      () => setSeconds(s => (s === null ? null : s - 1)),
      1000,
    )
    return () => clearTimeout(timer)
  }, [seconds])

  const submitNow = useCallback(async () => {
    const answer = pendingRef.current
    if (!answer || submittingRef.current || confirmedRef.current) return
    submittingRef.current = true
    setSubmitting(true)
    setFailed(false)
    try {
      const res = (await api.post(URL, answer)) as { recorded: boolean }
      if (!res.recorded) {
        // Telemetry was off when the answer arrived: nothing was
        // stored or sent, so the poll is gone (not thanked).
        hideAndForget()
        return
      }
      confirmedRef.current = true
      pendingRef.current = null
      setSeconds(null)
      setDone(true)
    } catch {
      setSeconds(null)
      setFailed(true)
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }, [hideAndForget])

  useEffect(() => {
    if (seconds === 0) void submitNow()
  }, [seconds, submitNow])

  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setEligible(false), THANKS_MS)
    return () => clearTimeout(timer)
  }, [done])

  const flushPending = useCallback(() => {
    if (confirmedRef.current || flushedRef.current) return
    const answer = pendingRef.current
    if (!answer) return
    flushedRef.current = true
    flushAnswer(answer)
  }, [])

  useEffect(() => {
    window.addEventListener('pagehide', flushPending)
    return () => {
      window.removeEventListener('pagehide', flushPending)
      // Switching settings tab (or leaving Settings) unmounts this card.
      flushPending()
    }
  }, [flushPending])

  const choose = (nextWants: boolean, nextPay: boolean | null) => {
    if (submittingRef.current || submitting || done) return
    const answer: Answer = {
      wants: nextWants,
      pay: nextWants ? nextPay : null,
    }
    pendingRef.current = answer
    setWants(nextWants)
    setPay(answer.pay)
    setFailed(false)
    // A complete answer starts the countdown; "want" alone waits for the
    // second question (leaving now still submits what was picked).
    const complete = answer.pay !== null || !answer.wants
    setSeconds(complete ? COUNTDOWN_SECONDS : null)
  }

  if (!eligible) return null

  const choiceClass = (selected: boolean) =>
    `${CHOICE} ${selected ? CHOICE_ON : CHOICE_OFF}`

  return (
    <div
      className="bg-white rounded-lg border border-gray-200 p-4"
      data-testid="web-access-poll"
    >
      <h3 className="font-semibold">{t('webAccessPoll.title')}</h3>
      <p className="text-sm text-gray-500 mt-1">
        {t('webAccessPoll.description')}
      </p>
      {done ? (
        <p
          className="text-sm text-gray-700 mt-3"
          data-testid="web-access-poll-thanks"
        >
          {t('webAccessPoll.thanks')}
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          <div>
            <p className="text-sm font-medium text-gray-700">
              {t('webAccessPoll.q1')}
            </p>
            <div
              role="group"
              aria-label={t('webAccessPoll.q1')}
              className="flex flex-wrap gap-2 mt-2"
            >
              <button
                type="button"
                aria-pressed={wants === true}
                disabled={submitting}
                onClick={() => choose(true, wants === true ? pay : null)}
                className={choiceClass(wants === true)}
              >
                {t('webAccessPoll.want')}
              </button>
              <button
                type="button"
                aria-pressed={wants === false}
                disabled={submitting}
                onClick={() => choose(false, null)}
                className={choiceClass(wants === false)}
              >
                {t('webAccessPoll.dontWant')}
              </button>
            </div>
          </div>
          {wants === true && (
            <div data-testid="web-access-poll-level2">
              <p className="text-sm font-medium text-gray-700">
                {t('webAccessPoll.q2')}
              </p>
              <div
                role="group"
                aria-label={t('webAccessPoll.q2')}
                className="flex flex-wrap gap-2 mt-2"
              >
                <button
                  type="button"
                  aria-pressed={pay === true}
                  disabled={submitting}
                  onClick={() => choose(true, true)}
                  className={choiceClass(pay === true)}
                >
                  {t('webAccessPoll.willing')}
                </button>
                <button
                  type="button"
                  aria-pressed={pay === false}
                  disabled={submitting}
                  onClick={() => choose(true, false)}
                  className={choiceClass(pay === false)}
                >
                  {t('webAccessPoll.notWilling')}
                </button>
              </div>
            </div>
          )}
          {seconds !== null && seconds > 0 && (
            <p
              className="text-xs text-gray-500"
              data-testid="web-access-poll-countdown"
            >
              {t('webAccessPoll.countdown', { seconds })}
            </p>
          )}
          {failed && (
            <p
              className="text-xs text-red-600"
              data-testid="web-access-poll-error"
            >
              {t('webAccessPoll.error')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
