import type { RootState } from '../../store'
import { frameworkFrameId, visibleAppView, type AppViewReport } from './frameHost'

/** The app view a chat message carries: what the app beside the chat showed
 *  when the message was sent, and which app that is. */
export interface MessageAppView extends AppViewReport {
  path: string
  appId: string
  name: string
}

/**
 * The view of the app whose frame is on screen beside a chat, as its page
 * last reported it. Nothing when that app is hidden, gone, or reports no view.
 */
export function messageAppView(state: RootState, frameId: string | undefined): MessageAppView | undefined {
  const report = frameId ? visibleAppView(frameId) : null
  if (!report || !Object.keys(report).length) return undefined
  const app = state.agentApp.framework.apps.find(row => frameworkFrameId(row.path, row.id) === frameId)
  return app ? { path: app.path, appId: app.id, name: app.name, ...report } : undefined
}
