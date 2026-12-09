// Shared mascot vocabulary. Lives at the ui_layer level so a future CLI mascot
// can reuse the same state names even if it can't reuse the React component.
// Nothing in this module reads an app store: the host app hands the mascot
// these shapes (see agentContext.ts and MascotDisplay's `bubble` prop).

export type MascotState =
  // Agent states, resolved by the host app from its own status signals
  | 'idle'
  // 'resting' is the holding state for the 30-minute pre-sleep window:
  // the agent is idle but the mascot still looks awake.
  | 'resting'
  | 'thinking'
  | 'working'
  | 'waiting'
  | 'paused'
  | 'error'
  // Agent App lifecycle states (the app launch screen)
  | 'launching'
  | 'stopped'

export interface MascotPose {
  /** Sleeping silhouette + closed eyes + sleep Z's */
  sleeping: boolean
}

/** What the host app tells the mascot about its agent. The browser frontend
 *  builds it in its useMascotState hook and provides it through
 *  MascotAgentContext; any other host provides its own. */
export interface MascotStateSnapshot {
  state: MascotState
  /** Total completed actions. CraftBotMascot wiggles when this rises. */
  completedCount: number
  /** Count of finished work runs (the agent going busy to quiet without
   *  errors). A rise fires the happy reaction. Monotonic. */
  successTaskCount: number
  /** Count of activity items in an aborted status ('cancelled' or 'error').
   *  A rise fires the frustrated reaction. */
  abortedTaskCount: number
  /** Restart the idle-to-sleep countdown. Clicking a sleeping mascot calls
   *  this to wake it. */
  resetIdleTimer: () => void
}

export type MascotActionStatus = 'running' | 'completed' | 'error' | 'cancelled'

/** One action line in the speech bubble.
 *  - `status` drives the icon (spinner / check / X / ban).
 *  - `label` is the primary line, sans-serif, slightly heavier.
 *  - `body` is the optional secondary line, sans by default.
 *  - `bodyMono: true` switches the body to a monospace font; use for
 *    paths, commands, regex patterns, and other code-like content. */
export interface MascotActionFormat {
  status: MascotActionStatus
  label: string
  body?: string
  bodyMono?: boolean
}

/** What the speech bubble should render. `null` (where a bubble is
 *  expected) means "no bubble at all". */
export type NarrationContent =
  | { kind: 'action'; format: MascotActionFormat }
  | { kind: 'message'; text: string }
  | { kind: 'thinking' }
  | { kind: 'waiting' }
