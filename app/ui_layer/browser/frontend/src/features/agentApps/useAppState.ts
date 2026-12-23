import { useTranslation } from 'react-i18next'
import { settingsLayoutStyles as layout } from '../../pages/Settings/SettingsLayout'
import type { FrameworkLifecycleResult, FrameworkRegistryApp } from '../../types'

/** How an app reads right now: its status text, its dot, and what needs attention. */
export function useAppState(app: FrameworkRegistryApp, job: FrameworkLifecycleResult | undefined, stale: boolean) {
  const { t } = useTranslation(['settings', 'agentapp'])
  const busy = job?.status === 'running'
  const launching = busy && job?.operation === 'start'
  const stopping = busy && job?.operation === 'stop'
  const status = launching ? t('settings:agentApp.status.launching')
    : app.status === 'stopped' || stopping ? t('settings:agentApp.status.notRunning')
    : t(`agentapp:registry.status.${app.status}`)
  const dot = launching ? layout.dotWarn
    : app.status === 'running' && !stopping ? layout.dotOn
    : app.status === 'unreachable' || app.status === 'missing' ? layout.dotError : ''
  // A missing or unreachable app, a status that may be out of date, or a
  // lifecycle command that failed or left something running.
  const warning = [
    ...(app.status === 'missing' || app.status === 'unreachable' ? [t(`agentapp:registry.status.${app.status}`)] : []),
    ...(stale ? [t('agentapp:registry.lastKnown', { status })] : []),
    ...(job?.status === 'error' ? [job.message || t('agentapp:registry.lifecycle.failed')] : []),
    ...(job?.status === 'unknown' ? [t('agentapp:registry.lifecycle.unknown')] : []),
    ...(job?.remaining && job.operation === 'stop' && job.status !== 'running' ? [t('agentapp:registry.lifecycle.remaining')] : []),
  ]
  return { busy, launching, status, dot, warning, active: app.status === 'running' || launching }
}
