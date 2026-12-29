import { useSyncExternalStore } from 'react'
import { register } from '../store/socket/messageRegistry'
import type { AppConsent } from './notices'

// Agent Apps that asked to use the agent and may not yet. CraftBot says so
// when it holds a request back; the app's own page asks the same question.

let waiting: AppConsent[] = []
const listeners = new Set<() => void>()
const set = (next: AppConsent[]) => { waiting = next; listeners.forEach(listener => listener()) }

register('agent_app_consent', data => {
  const app = data as AppConsent
  set([...waiting.filter(other => other.path !== app.path), app])
})

export const consentSettled = (path: string) => set(waiting.filter(app => app.path !== path))
// Decided in any window, on the app's own page too.
register('agent_app_consent_settled', data => consentSettled((data as { path: string }).path))

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
export const useConsents = () => useSyncExternalStore(subscribe, () => waiting)
