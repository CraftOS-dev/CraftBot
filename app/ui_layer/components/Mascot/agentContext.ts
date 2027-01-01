import { createContext, useContext } from 'react'
import type { MascotStateSnapshot } from './types'

// The mascot never reads an app store itself. The host app puts its agent's
// state into this context (the browser frontend does it once, in its
// MascotAgentProvider), and every live mascot reads it through useMascot.
// One provider means every mascot on screen wakes, sleeps and reacts together.
//
// Outside a provider the mascot is simply awake and quiet.

const AWAKE_AND_QUIET: MascotStateSnapshot = {
  name: 'CraftBot',
  state: 'resting',
  completedCount: 0,
  successTaskCount: 0,
  abortedTaskCount: 0,
  resetIdleTimer: () => {},
}

export const MascotAgentContext = createContext<MascotStateSnapshot>(AWAKE_AND_QUIET)

export function useMascotAgent(): MascotStateSnapshot {
  return useContext(MascotAgentContext)
}
