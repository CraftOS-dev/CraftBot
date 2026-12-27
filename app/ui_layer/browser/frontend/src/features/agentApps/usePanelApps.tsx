import { Box } from 'lucide-react'
import type { AppsPanelMode } from '../../components/ChatWorkspace/ChatWorkspace'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { FrameworkView } from '../../pages/AgentApp/FrameworkAppPage'
import { useAppSelector } from '../../store/hooks'
import { RESOURCES, useResource } from '../../store/resources'
import { selectAgentAppCatalogLoaded } from '../../store/selectors/agentApp'
import { selectSessionById } from '../../store/selectors/sessions'
import { frameworkKey, sessionAppKey } from './frameworkIdentity'

/**
 * The installed app a chat opens with, in its panel. (A session of an app has
 * that app beside it for good: AppSessionPage.) The session itself
 * remembers it (SessionInfo.shownAppKey), so it is the same in every window
 * and after a reload, and the app's own panel lists the session. Presentation
 * only: showing an app never launches, stops or deletes it. While it is on
 * screen, the chat's messages carry the view the app reports
 * (features/agentApps/appView.ts).
 */
export function usePanelApps(sessionId: string, enabled: boolean, visible = true): AppsPanelMode | undefined {
  useResource(enabled ? RESOURCES.agentAppsList : null)
  const { setSessionApp } = useWebSocket()
  const loaded = useAppSelector(selectAgentAppCatalogLoaded)
  const registry = useAppSelector(s => s.agentApp.framework)
  const shownKey = useAppSelector(s => sessionAppKey(selectSessionById(s, sessionId)?.shownAppKey))
  if (!enabled) return undefined
  // A message can name an app by the id it had before it moved to the registry.
  const find = (id: string) => {
    const key = registry.aliases[id] || id
    return registry.apps.find(app => frameworkKey(app.path, app.id) === key)
  }
  const shown = find(shownKey)
  return {
    choices: registry.apps.map(app => ({ id: frameworkKey(app.path, app.id), title: app.name, icon: <Box size={14} /> })),
    loaded,
    selected: shown ? { id: shownKey, title: shown.name, icon: <Box size={16} /> } : null,
    select: id => {
      const app = find(id)
      if (app && app !== shown) setSessionApp(sessionId, { path: app.path, appId: app.id })
    },
    clear: () => setSessionApp(sessionId, null),
    canOpenProject: id => !!find(id),
    render: (id, moving, interactive) => {
      const app = find(id)
      return app ? <FrameworkView key={id} path={app.path} appId={app.id} sessionId={sessionId} blocked={!interactive || moving || !visible} /> : null
    },
  }
}
