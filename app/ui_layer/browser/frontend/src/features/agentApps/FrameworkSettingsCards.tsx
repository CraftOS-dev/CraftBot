import { useEffect, useRef, useState, type Ref } from 'react'
import { AlertTriangle, ChevronRight, Download, Loader2, Trash2 } from 'lucide-react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../../components/ui/IconButton'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { usePersistedSet } from '../../hooks'
import { useAppSelector } from '../../store/hooks'
import { UI_STATE } from '../../store/uiState'
import { frameworkAppKey } from '../../store/slices/agentAppSlice'
import type { FrameworkLifecycleResult, FrameworkRegistryApp } from '../../types'
import { frameworkKey } from './frameworkIdentity'
import { FrameworkAppActions, useFrameworkAppSettings } from './FrameworkAppActions'
import { FrameworkAppControls } from './FrameworkAppControls'
import { FrameworkAppDelete } from './FrameworkAppDialogs'
import { AppSettingsInfo } from '../../pages/Settings/AgentAppSettingsCard'
import {
  SettingsBlock,
  SettingsEmpty,
  SettingsRow,
  SettingsSection,
  settingsLayoutStyles as layout,
} from '../../pages/Settings/SettingsLayout'
import settingsStyles from '../../pages/Settings/SettingsPage.module.css'
import tabStyles from '../../pages/Settings/AgentAppSettings.module.css'

/** One app: its name with a state dot, its actions, and its settings when expanded. */
function RegistrySettingsRow({ app, expanded, onToggle, onDelete, rowRef, stale, job }: {
  app: FrameworkRegistryApp; expanded: boolean; onToggle: () => void; onDelete: () => void; rowRef?: Ref<HTMLElement>; stale: boolean; job?: FrameworkLifecycleResult
}) {
  const { t } = useTranslation(['settings', 'agentapp', 'common'])
  const busy = job?.status === 'running'
  const operation = job?.operation
  const settings = useFrameworkAppSettings(app.path, app.id, expanded && app.status !== 'missing', app.status, !!app.connection)
  const launching = busy && operation === 'start'
  const stopping = busy && operation === 'stop'
  const status = launching ? t('settings:agentApp.status.launching')
    : app.status === 'stopped' || stopping ? t('settings:agentApp.status.notRunning')
    : t(`agentapp:registry.status.${app.status}`)
  const dot = launching ? layout.dotWarn
    : app.status === 'running' && !stopping ? layout.dotOn
    : app.status === 'unreachable' ? layout.dotError : ''
  // What needs attention: a missing or unreachable app, a status that may be
  // out of date, a lifecycle command that failed or left something running.
  const warning = [
    ...(app.status === 'missing' || app.status === 'unreachable' ? [t(`agentapp:registry.status.${app.status}`)] : []),
    ...(stale ? [t('agentapp:registry.lastKnown', { status })] : []),
    ...(job?.status === 'error' ? [job.message || t('agentapp:registry.lifecycle.failed')] : []),
    ...(job?.status === 'unknown' ? [t('agentapp:registry.lifecycle.unknown')] : []),
    ...(job?.remaining && job.operation === 'stop' && job.status !== 'running' ? [t('agentapp:registry.lifecycle.remaining')] : []),
  ]
  const exportApp = () => {
    if (!expanded) onToggle()
    void settings.manage('export')
  }
  return <article ref={rowRef} aria-label={`${app.name} settings`}>
    <SettingsRow
      label={app.name}
      icon={<span className={`${layout.dot} ${dot}`} />}
      tip={busy && job?.message ? job.message : undefined}
      warning={warning.length ? warning : undefined}
      muted={app.status !== 'running' && !launching}
    >
      {!app.connection && <IconButton
        icon={settings.busy ? <Loader2 size={16} className={settingsStyles.spinning} /> : <Download size={16} />}
        tooltip={t('settings:agentApp.exportProject')}
        aria-label={`${t('settings:agentApp.exportProject')}: ${app.name}`}
        disabled={stale || busy || settings.busy || app.status === 'missing'}
        onClick={exportApp}
      />}
      <IconButton
        icon={<Trash2 size={16} />}
        tooltip={app.connection ? 'Disconnect app' : t('settings:agentApp.deleteProject')}
        aria-label={`${app.connection ? 'Disconnect' : 'Delete'} ${app.name}`}
        disabled={stale || busy || settings.busy}
        onClick={onDelete}
      />
      <IconButton
        icon={<ChevronRight size={16} className={`${tabStyles.chevron} ${expanded ? tabStyles.chevronOpen : ''}`} />}
        tooltip={expanded ? t('common:actions.showLess') : t('common:actions.showMore')}
        aria-label={`${expanded ? t('common:actions.showLess') : t('common:actions.showMore')}: ${app.name}`}
        aria-expanded={expanded}
        onClick={onToggle}
      />
      <span className={tabStyles.lifecycle}><FrameworkAppControls app={app} compact /></span>
    </SettingsRow>
    {expanded && <SettingsBlock>
      <div className={tabStyles.appPanel}>
        <AppSettingsInfo path={app.path} rows={app.connection ? [{ label: 'Account', value: app.connection.principalName || app.connection.principal }] : [
          { label: t('settings:agentApp.frontendPort'), value: settings.maintenance?.port ?? '—' },
          { label: t('settings:agentApp.backendPort'), value: settings.maintenance?.port ?? '—' },
          { label: t('settings:agentApp.projectId'), value: app.id },
        ]} />
        {app.status !== 'missing' && <FrameworkAppActions app={app} settings={settings} />}
      </div>
    </SettingsBlock>}
  </article>
}

/** Settings → Agent App: the Projects card, one row per registered app. */
export function FrameworkSettingsCards() {
  const { t } = useTranslation(['agentapp', 'settings', 'common'])
  const location = useLocation()
  const { requestAgentAppList } = useWebSocket()
  const snapshot = useAppSelector(s => s.agentApp.framework)
  const connected = useAppSelector(s => s.connection.connected)
  const jobs = useAppSelector(s => s.agentApp.frameworkLifecycle)
  const [expanded, setExpanded, toggle] = usePersistedSet(UI_STATE.settings.agentAppExpandedProjects)
  const [deleting, setDeleting] = useState<FrameworkRegistryApp | null>(null)
  const selectedCard = useRef<HTMLElement | null>(null)
  const query = new URLSearchParams(location.search)
  const selectedKey = query.get('path') && query.get('id') ? frameworkKey(query.get('path')!, query.get('id')!) : null
  useEffect(() => { requestAgentAppList() }, [requestAgentAppList])
  useEffect(() => {
    if (selectedKey) setExpanded(previous => new Set(previous).add(selectedKey))
  }, [selectedKey, setExpanded])
  useEffect(() => { selectedCard.current?.scrollIntoView({ block: 'nearest' }) }, [selectedKey, snapshot.apps.length])
  const stale = !connected || snapshot.status !== 'success'
  const loading = (snapshot.status === 'loading' || snapshot.status === 'idle') && !snapshot.apps.length
  const empty = snapshot.status === 'success' && !snapshot.apps.length && !snapshot.connected.length
  const notice = !connected ? t('registry.disconnected') : snapshot.status === 'error' ? t('registry.failed') : snapshot.warning
  return <>
    <SettingsSection>
      {notice && <div role="alert">
        <SettingsRow label={notice} icon={<AlertTriangle size={16} className={tabStyles.warn} />} />
      </div>}
      {loading && <SettingsEmpty>{t('settings:agentApp.loadingProjects')}</SettingsEmpty>}
      {empty && <SettingsEmpty>{t('settings:agentApp.noProjects')}</SettingsEmpty>}
      {snapshot.apps.map(app => {
        const key = frameworkKey(app.path, app.id)
        return <RegistrySettingsRow key={key} app={app} expanded={expanded.has(key)} onToggle={() => toggle(key)} onDelete={() => setDeleting(app)}
          stale={stale} job={jobs[frameworkAppKey(app.path, app.id)]} rowRef={key === selectedKey ? selectedCard : undefined} />
      })}
    </SettingsSection>
    {deleting && <FrameworkAppDelete app={deleting} onClose={() => setDeleting(null)} onDeleted={() => { setDeleting(null); requestAgentAppList() }} />}
  </>
}
