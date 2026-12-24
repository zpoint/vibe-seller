// The app shell's half of "set up AI first": every "new task" / "new
// schedule" button, and the workspace's AI chat switch, asks the server
// whether AI is set up before opening. Not set up → AiSetupPrompt instead,
// so nobody types out something no AI could answer.
//
// Checked on EVERY click, not only the first: the thing being prevented
// is "no usable AI", which is just as true for a user whose first task
// already failed or who deleted their only model. The server answers
// "set up" when it cannot tell, so this never becomes a new way to be
// blocked. Creating the task itself is not checked.
import { useRef, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { AiSetupPrompt, type AiPromptPurpose } from '../components/AiSetupPrompt'
import { aiSetupStore, fetchAiReadiness } from '../lib/aiSetup'
import { settingsTabToSlug } from '../lib/route'

export function useAiSetupGate() {
  const navigate = useNavigate()
  const [promptFor, setPromptFor] = useState<AiPromptPurpose | null>(null)
  const checking = useRef(false)

  /** Open a create form, or the dialog when no AI is set up. */
  const guardOpen = async (
    open: () => void, purpose: AiPromptPurpose = 'task', blocked?: () => void,
  ) => {
    if (checking.current) return  // double click while asking
    checking.current = true
    try {
      const r = await fetchAiReadiness()
      if (r && !r.ready) {
        blocked?.()
        setPromptFor(purpose)
      } else open()
    } finally {
      checking.current = false
    }
  }

  /** A view switch happens at once; it is taken back, with the dialog,
   *  when no AI is set up. */
  const guardSwitch = (show: () => void, hide: () => void) => {
    show()
    return guardOpen(() => {}, 'chat', hide)
  }

  const prompt = promptFor ? (
    <AiSetupPrompt
      purpose={promptFor}
      onChoose={choice => {
        if (choice === 'docs') return  // new tab; this dialog stays
        setPromptFor(null)
        if (choice === 'settings') {
          aiSetupStore.requestGuide()
          navigate({ to: '/settings/$tab', params: { tab: settingsTabToSlug('aiAgent') } })
        }
      }}
    />
  ) : null

  return { guardOpen, guardSwitch, prompt }
}
