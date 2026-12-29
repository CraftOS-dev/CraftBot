import type { ReactNode } from 'react'
import { MascotAgentContext } from '@mascot'
import { useMascotState } from './useMascotState'

/** Feeds the browser's agent state to every live mascot (New Chat hero,
 *  Agent App build view; a conversation's mascot adds what happens in it, see
 *  ChatMascot). One snapshot for all of them, so they sleep, wake and react
 *  together; the store subscription lives here, so a status change re-renders
 *  the mascots and nothing around them. */
export function MascotAgentProvider({ children }: { children: ReactNode }) {
  const snapshot = useMascotState()
  return <MascotAgentContext.Provider value={snapshot}>{children}</MascotAgentContext.Provider>
}
