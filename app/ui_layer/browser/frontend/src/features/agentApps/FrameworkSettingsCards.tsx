import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AlertTriangle, Download, ExternalLink, Loader2, Package, Trash2 } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/Button'
import { InfoTip } from '../../components/ui/InfoTip'
import { ResampledImage } from '../../components/ui/ResampledImage'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { useAppSelector } from '../../store/hooks'
import { frameworkAppKey } from '../../store/slices/agentAppSlice'
import type { FrameworkLifecycleResult, FrameworkRegistryApp } from '../../types'
import { frameworkKey, frameworkRoute } from './frameworkIdentity'
import { FrameworkAppActions, useFrameworkAppSettings } from './FrameworkAppActions'
import { FrameworkAppControls } from './FrameworkAppControls'
import { FrameworkAppDelete } from './FrameworkAppDialogs'
import { AppSettingsInfo } from '../../pages/Settings/AgentAppSettingsCard'
import {
  SettingsBlock,
  SettingsEmpty,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
  settingsLayoutStyles as layout,
} from '../../pages/Settings/SettingsLayout'
import settingsStyles from '../../pages/Settings/SettingsPage.module.css'
import tabStyles from '../../pages/Settings/AgentAppSettings.module.css'

/** How an app reads right now: its status text, its dot, and what needs attention. */
function useAppState(app: FrameworkRegistryApp, job: FrameworkLifecycleResult | undefined, stale: boolean) {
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

/** The app's screenshot (its thumbnail.png), or a neutral tile without one. */
function AppThumbnail({ app, className }: { app: FrameworkRegistryApp; className: string }) {
  const [failed, setFailed] = useState(false)
  return (
    <span className={`${tabStyles.thumb} ${className}`}>
      {app.thumbnail && !failed
        ? <ResampledImage src={app.thumbnail} alt="" className={tabStyles.thumbImage} onError={() => setFailed(true)} />
        : <Package size={28} className={tabStyles.thumbIcon} aria-hidden />}
    </span>
  )
}

/** One app in the gallery: its screenshot, state and name; the card opens its settings. */
function AppCard({ app, job, stale, onOpen }: {
  app: FrameworkRegistryApp; job?: FrameworkLifecycleResult; stale: boolean; onOpen: () => void
}) {
  const { t } = useTranslation('settings')
  const state = useAppState(app, job, stale)
  return (
    <article className={tabStyles.card}>
      <button type="button" className={tabStyles.cardOpen} onClick={onOpen} aria-label={t('agentApp.openSettings', { name: app.name })}>
        <AppThumbnail app={app} className={tabStyles.cardThumb} />
        <span className={tabStyles.cardFoot}>
          <span className={`${layout.dot} ${state.dot}`} />
          <span className={`${tabStyles.cardName} ${state.active ? '' : tabStyles.cardNameMuted}`} title={app.name}>{app.name}</span>
          {state.warning.length > 0 && <AlertTriangle size={13} className={tabStyles.warn} aria-hidden />}
        </span>
      </button>
      {app.status !== 'missing' && (
        <span className={`${tabStyles.lifecycle} ${tabStyles.cardLifecycle}`}><FrameworkAppControls app={app} compact /></span>
      )}
    </article>
  )
}

/** One app's settings: everything about it on its own page, under a breadcrumb. */
function AppPage({ app, job, stale, onBack, onDeleted }: {
  app: FrameworkRegistryApp; job?: FrameworkLifecycleResult; stale: boolean; onBack: () => void; onDeleted: () => void
}) {
  const { t } = useTranslation(['settings', 'agentapp', 'common'])
  const navigate = useNavigate()
  const state = useAppState(app, job, stale)
  const present = app.status !== 'missing'
  const settings = useFrameworkAppSettings(app.path, app.id, present, app.status, !!app.connection)
  const [deleting, setDeleting] = useState(false)
  const locked = stale || state.busy || settings.busy
  return (
    <SettingsPanel title={app.name} parent={{ label: t('settings:nav.agent_app'), onClick: onBack }}>
      <SettingsSection>
        <SettingsBlock>
          <div className={tabStyles.hero}>
            <AppThumbnail app={app} className={tabStyles.heroThumb} />
            <div className={tabStyles.heroSide}>
              <span className={tabStyles.heroState}>
                <span className={`${layout.dot} ${state.dot}`} />
                {state.status}
                {state.warning.length > 0 && (
                  <InfoTip
                    label={t('settings:layout.attention', { name: app.name })}
                    lines={state.warning}
                    icon={<AlertTriangle size={13} className={tabStyles.warn} />}
                  />
                )}
                {state.busy && job?.message && <InfoTip label={t('settings:layout.about', { name: app.name })} lines={[job.message]} />}
              </span>
              {present && (
                <div className={tabStyles.heroActions}>
                  <Button variant="secondary" icon={<ExternalLink size={14} />} onClick={() => navigate(frameworkRoute(app.path, app.id))}>
                    {t('common:actions.open')}
                  </Button>
                  <span className={tabStyles.lifecycle}><FrameworkAppControls app={app} compact /></span>
                </div>
              )}
            </div>
          </div>
        </SettingsBlock>
      </SettingsSection>

      {present && (
        <AppSettingsInfo
          title={t('settings:agentApp.sections.details')}
          path={app.path}
          rows={app.connection ? [{ label: 'Account', value: app.connection.principalName || app.connection.principal }] : [
            { label: t('settings:agentApp.frontendPort'), value: settings.maintenance?.port ?? '—' },
            { label: t('settings:agentApp.backendPort'), value: settings.maintenance?.port ?? '—' },
            { label: t('settings:agentApp.projectId'), value: app.id },
          ]}
        />
      )}
      {present && <FrameworkAppActions app={app} settings={settings} />}

      <SettingsSection title={t('settings:agentApp.sections.data')}>
        {present && !app.connection && (
          <SettingsRow label={t('settings:agentApp.exportProject')}>
            <Button
              variant="secondary"
              icon={settings.busy ? <Loader2 size={14} className={settingsStyles.spinning} /> : <Download size={14} />}
              disabled={locked}
              onClick={() => void settings.manage('export')}
            >
              {t('settings:agentApp.export')}
            </Button>
          </SettingsRow>
        )}
        <SettingsRow label={app.connection ? 'Disconnect app' : t('settings:agentApp.deleteProject')}>
          <Button variant="danger" icon={<Trash2 size={14} />} disabled={locked} onClick={() => setDeleting(true)}>
            {app.connection ? t('common:actions.disconnect') : t('common:actions.delete')}
          </Button>
        </SettingsRow>
      </SettingsSection>

      {deleting && <FrameworkAppDelete app={app} onClose={() => setDeleting(false)} onDeleted={() => { setDeleting(false); onDeleted() }} />}
    </SettingsPanel>
  )
}

/**
 * Settings → Agent App: a gallery of every registered app; a card opens that
 * app's settings in place, with a breadcrumb back. A link with ?path=&id=
 * opens an app's settings directly.
 */
export function FrameworkSettingsCards() {
  const { t } = useTranslation(['agentapp', 'settings', 'common'])
  const location = useLocation()
  const { requestAgentAppList } = useWebSocket()
  const snapshot = useAppSelector(s => s.agentApp.framework)
  const connected = useAppSelector(s => s.connection.connected)
  const jobs = useAppSelector(s => s.agentApp.frameworkLifecycle)
  const query = new URLSearchParams(location.search)
  const linkedKey = query.get('path') && query.get('id') ? frameworkKey(query.get('path')!, query.get('id')!) : null
  const [selectedKey, setSelectedKey] = useState<string | null>(linkedKey)
  useEffect(() => { requestAgentAppList() }, [requestAgentAppList])
  useEffect(() => { if (linkedKey) setSelectedKey(linkedKey) }, [linkedKey])

  const selected = selectedKey ? snapshot.apps.find(app => frameworkKey(app.path, app.id) === selectedKey) : undefined
  // An app that left the registry (deleted elsewhere) returns to the gallery.
  useEffect(() => {
    if (selectedKey && snapshot.status === 'success' && !selected) setSelectedKey(null)
  }, [selectedKey, snapshot.status, selected])

  // Switching between the gallery and an app starts at the top of the page.
  const topRef = useRef<HTMLDivElement>(null)
  const firstRender = useRef(true)
  useLayoutEffect(() => {
    if (firstRender.current) { firstRender.current = false; return }
    topRef.current?.scrollIntoView({ block: 'start' })
  }, [selectedKey])

  const stale = !connected || snapshot.status !== 'success'
  const loading = (snapshot.status === 'loading' || snapshot.status === 'idle') && !snapshot.apps.length
  const empty = snapshot.status === 'success' && !snapshot.apps.length && !snapshot.connected.length
  const notice = !connected ? t('registry.disconnected') : snapshot.status === 'error' ? t('registry.failed') : snapshot.warning

  return (
    <div ref={topRef}>
      {selected ? (
        <AppPage
          app={selected}
          job={jobs[frameworkAppKey(selected.path, selected.id)]}
          stale={stale}
          onBack={() => setSelectedKey(null)}
          onDeleted={() => { setSelectedKey(null); requestAgentAppList() }}
        />
      ) : (
        <SettingsPanel title={t('settings:nav.agent_app')} count={snapshot.apps.length || undefined}>
          {notice && (
            <SettingsSection>
              <div role="alert">
                <SettingsRow label={notice} icon={<AlertTriangle size={16} className={tabStyles.warn} />} />
              </div>
            </SettingsSection>
          )}
          {loading && <SettingsSection><SettingsEmpty>{t('settings:agentApp.loadingProjects')}</SettingsEmpty></SettingsSection>}
          {empty && <SettingsSection><SettingsEmpty>{t('settings:agentApp.noProjects')}</SettingsEmpty></SettingsSection>}
          {snapshot.apps.length > 0 && (
            <div className={tabStyles.gallery}>
              {snapshot.apps.map(app => {
                const key = frameworkKey(app.path, app.id)
                return (
                  <AppCard
                    key={key}
                    app={app}
                    job={jobs[frameworkAppKey(app.path, app.id)]}
                    stale={stale}
                    onOpen={() => setSelectedKey(key)}
                  />
                )
              })}
            </div>
          )}
        </SettingsPanel>
      )}
    </div>
  )
}
