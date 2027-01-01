import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { LoadingMascot, MascotAgentContext, StandingMascot, useMascotAgent, type MascotState, type MascotStateSnapshot } from '@mascot'
import { useAppSelector } from '../../store/hooks'
import { selectSessionBusy, selectSessionRunState } from '../../store/selectors/agent'
import { selectConnected } from '../../store/selectors/connection'
import { selectOpenQuestionSets, selectSessionMessages } from '../../store/selectors/messages'
import styles from './Mascot.module.css'

// The mascot in a conversation: there is one, outside the line everything
// else starts on. While the agent works in THIS conversation it hops on the
// spot beside the row of that work; else it stands beside the agent's latest
// message, and sleeps when all mascots do.

const SIZE = 40

/** The message it stands beside; null while it is beside the running work. */
const MascotMessage = createContext<string | null>(null)

function useSessionSnapshot(sessionId: string): MascotStateSnapshot {
  const everywhere = useMascotAgent()
  const connected = useAppSelector(selectConnected)
  const busy = useAppSelector(state => selectSessionBusy(state, sessionId)) && connected
  const asking = useAppSelector(state => selectOpenQuestionSets(state, sessionId).length > 0)
  const stopping = useAppSelector(state => selectSessionRunState(state, sessionId) === 'stopping')
  const failed = useAppSelector(state => {
    const messages = selectSessionMessages(state, sessionId)
    return messages[messages.length - 1]?.style === 'error'
  })

  // Its face shows how a run ended. Not for a run the user stopped, one that
  // asks something, or another conversation.
  const [ended, setEnded] = useState({ well: 0, badly: 0 })
  const before = useRef({ sessionId, busy, stopping })
  useEffect(() => {
    const was = before.current
    before.current = { sessionId, busy, stopping }
    if (was.sessionId !== sessionId || !was.busy || busy || was.stopping || !connected || asking) return
    setEnded(count => (failed ? { ...count, badly: count.badly + 1 } : { ...count, well: count.well + 1 }))
  }, [sessionId, busy, stopping, connected, asking, failed])

  const state: MascotState = busy ? 'working' : everywhere.state === 'idle' ? 'idle' : 'resting'
  const { name, resetIdleTimer } = everywhere
  return useMemo(() => ({
    name, state, completedCount: 0, successTaskCount: ended.well, abortedTaskCount: ended.badly, resetIdleTimer,
  }), [name, state, ended, resetIdleTimer])
}

/** Around a conversation's timeline. `messageId`: see MascotMessage. */
export function ChatMascot({ sessionId, messageId, children }: { sessionId: string; messageId: string | null; children: ReactNode }) {
  const snapshot = useSessionSnapshot(sessionId)
  return <MascotAgentContext.Provider value={snapshot}>
    <MascotMessage.Provider value={messageId}>{children}</MascotMessage.Provider>
  </MascotAgentContext.Provider>
}

/** The mascot beside a message, if it is the one it stands beside. */
export function MessageMascot({ messageId }: { messageId: string }) {
  const here = useContext(MascotMessage) === messageId
  const working = useMascotAgent().state === 'working'
  if (!here) return null
  return <div className={styles.beside}>
    {working ? <LoadingMascot size={SIZE} /> : <StandingMascot size={SIZE} />}
  </div>
}

/** The mascot beside the row of the running work. */
export function RunMascot() {
  return <span className={`${styles.beside} ${styles.besideRow}`}><LoadingMascot size={SIZE} /></span>
}
