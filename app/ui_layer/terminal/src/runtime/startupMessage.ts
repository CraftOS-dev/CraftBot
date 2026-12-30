/**
 * A prompt given on the command line (`--message`), as a launcher such as
 * Omarchy's agent key passes one: it opens a new chat as if it had been typed
 * there, once the agent can take it. That is after the backend's first `init`
 * and, when the agent still needs onboarding, after onboarding, so a prompt
 * never reaches an agent that has no model yet. A client opened for a project
 * (`--folder`) opens its new chat at the same moment.
 */
import type { RootState } from '../state/store'

/** Whether the agent can take the startup message now. */
export function startupMessageReady(state: RootState, initSeen: boolean): boolean {
  return initSeen
    && state.connection.connected
    && state.tui.hello !== null
    && !state.onboarding.needsHardOnboarding
    && !state.tui.screens.some(screen => screen.id === 'onboarding')
}

/** Whether a client that shows only the setup (`--setup`) is done: the agent
 *  is set up and the user closed what this client opened for it. */
export function setupDone(state: RootState, initSeen: boolean): boolean {
  return startupMessageReady(state, initSeen) && state.tui.screens.length === 0
}
