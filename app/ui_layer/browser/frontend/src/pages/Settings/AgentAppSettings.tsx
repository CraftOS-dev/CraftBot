import { RESOURCES, useResource } from '../../store/resources'
import { FrameworkSettingsCards } from '../../features/agentApps/FrameworkSettingsCards'

/** Settings → Agent App: the app gallery, or one app's settings page. */
export function AgentAppSettings() {
  useResource(RESOURCES.agentAppsList)
  return <FrameworkSettingsCards />
}
