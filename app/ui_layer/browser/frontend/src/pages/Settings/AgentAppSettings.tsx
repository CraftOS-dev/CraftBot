import { useTranslation } from 'react-i18next'
import { RESOURCES, useResource } from '../../store/resources'
import { FrameworkSettingsCards } from '../../features/agentApps/FrameworkSettingsCards'
import { SettingsPanel } from './SettingsLayout'

export function AgentAppSettings() {
  const { t } = useTranslation('settings')
  useResource(RESOURCES.agentAppsList)
  return (
    <SettingsPanel title={t('nav.agent_app')}>
      <FrameworkSettingsCards />
    </SettingsPanel>
  )
}
