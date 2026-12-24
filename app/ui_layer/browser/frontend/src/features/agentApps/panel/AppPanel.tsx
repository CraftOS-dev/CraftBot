import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Box, Globe } from 'lucide-react'
import { Chat } from '../../../components/Chat'
import { InfoTip } from '../../../components/ui/InfoTip'
import { useWebSocket } from '../../../contexts/WebSocketContext'
import { usePersistedState } from '../../../hooks'
import { useAppSelector } from '../../../store/hooks'
import { frameworkAppKey } from '../../../store/slices/agentAppSlice'
import { UI_STATE, type AppPanelTab } from '../../../store/uiState'
import { settingsLayoutStyles as layout } from '../../../pages/Settings/SettingsLayout'
import type { FrameworkRegistryApp } from '../../../types'
import { FrameworkAppActions, useFrameworkAppSettings } from '../FrameworkAppActions'
import { FrameworkAppControls } from '../FrameworkAppControls'
import { frameworkFrameId } from '../frameHost'
import { appDraftId } from '../frameworkIdentity'
import { useAppState } from '../useAppState'
import { CAPABILITIES_START, type CapabilitiesView } from './AppCapabilities'
import { AppInfoTab } from './AppInfoTab'
import { AppSessions } from './AppSessions'
import { useAppInfo } from './useAppInfo'
import styles from './AppPanel.module.css'

const TABS: AppPanelTab[] = ['sessions', 'settings', 'info']

/**
 * The panel beside an app: its sessions, its settings and what there is to
 * know about it, over an input that starts a new session in the app. The app
 * is for the person alone: opening it starts nothing, and every session
 * lives under Chat & Task, where it opens with the app beside it.
 */
export function AppPanel({ app, visible, themeRequest }: {
  app: FrameworkRegistryApp
  /** False while the panel is hidden beside the app. */
  visible: boolean
  /** Opens the app's themes each time it changes to a new value. */
  themeRequest?: string
}) {
  const { t } = useTranslation('agentapp')
  const navigate = useNavigate()
  const location = useLocation()
  const [tab, setTab] = usePersistedState(UI_STATE.agentApp.panelTab)
  const [theme, setTheme] = useState<string>()
  const [capabilities, setCapabilities] = useState<CapabilitiesView>(CAPABILITIES_START)
  // The pointer on its way to Info: read what takes a moment before the click.
  const [infoSoon, setInfoSoon] = useState(false)
  const info = useAppInfo(app, visible, tab === 'info' || infoSoon)
  const job = useAppSelector(state => state.agentApp.frameworkLifecycle[frameworkAppKey(app.path, app.id)])
  const stale = useAppSelector(state => !state.connection.connected || state.agentApp.framework.status !== 'success')
  const state = useAppState(app, job, stale)
  const tabs = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLElement>(null)
  const request = useAppSelector(state => state.agentApp.pageRequest)
  const seenRequest = useRef(request)

  useEffect(() => {
    if (!themeRequest) return
    setTab('settings')
    setTheme(themeRequest)
    // Asked for once: a reload or going back here must not ask again.
    navigate(location.pathname + location.search, { replace: true, state: null })
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeRequest])

  // The person asked for work in the app: show it beside the app. Never while
  // they use the panel itself or have something written in it.
  useEffect(() => {
    if (!request || request === seenRequest.current) return
    seenRequest.current = request
    const section = panel.current
    if (request.path !== app.path || request.appId !== app.id || !visible || !section) return
    if (section.contains(document.activeElement) || section.querySelector('textarea')?.value) return
    navigate(`/session/${request.sessionId}`)
  }, [request, app.path, app.id, visible, navigate])

  const onTabKeyDown = (event: KeyboardEvent) => {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
    if (!step) return
    event.preventDefault()
    const to = (TABS.indexOf(tab) + step + TABS.length) % TABS.length
    setTab(TABS[to])
    tabs.current?.querySelectorAll<HTMLButtonElement>('[role=tab]')[to]?.focus()
  }

  return <section ref={panel} className={styles.panel} aria-label={t('panel.label', { name: app.name })}>
    <header className={styles.head}>
      <span className={styles.mark}>{app.connection ? <Globe size={16} /> : <Box size={16} />}</span>
      <h2 className={styles.name} title={app.name}>{app.name}</h2>
      <span className={styles.state}>
        <span className={`${layout.dot} ${state.dot}`} />
        {state.status}
        {state.warning.length > 0 && <InfoTip label={t('panel.attention', { name: app.name })} lines={state.warning}
          icon={<AlertTriangle size={13} className={styles.warning} />} />}
      </span>
      <span className={styles.gap} />
      <FrameworkAppControls app={app} panel />
    </header>
    <div ref={tabs} className={`${layout.segmented} ${styles.tabs}`} role="tablist" aria-label={t('panel.label', { name: app.name })} onKeyDown={onTabKeyDown}>
      {TABS.map(id => (
        <button key={id} type="button" role="tab" aria-selected={tab === id} tabIndex={tab === id ? 0 : -1}
          className={`${layout.segment} ${tab === id ? layout.segmentOn : ''}`} onClick={() => setTab(id)}
          {...(id === 'info' ? { onPointerEnter: () => setInfoSoon(true), onFocus: () => setInfoSoon(true) } : {})}>
          {t(`panel.tabs.${id}`)}
        </button>
      ))}
    </div>
    {/* Keyed by tab: each one opens at its top. */}
    <div key={tab} className={`${styles.body} ${tab === 'info' ? styles.bodyInfo : ''}`} role="tabpanel" aria-label={t(`panel.tabs.${tab}`)}
      data-chat-timeline="">
      {tab === 'sessions' ? <AppSessions app={app} />
        : tab === 'settings' ? <AppSettingsTab app={app} stale={stale} themeRequest={theme} />
        : <AppInfoTab app={app} info={info} capabilities={capabilities} onCapabilities={setCapabilities} />}
    </div>
    <Chat sessionId={appDraftId(app.path, app.id)} composerOnly placeholder={t('panel.newSession', { name: app.name })}
      appFrameId={frameworkFrameId(app.path, app.id)} />
  </section>
}

function AppSettingsTab({ app, stale, themeRequest }: { app: FrameworkRegistryApp; stale: boolean; themeRequest?: string }) {
  const navigate = useNavigate()
  const { requestAgentAppList } = useWebSocket()
  const settings = useFrameworkAppSettings(app.path, app.id, app.status !== 'missing', app.status, !!app.connection)
  return <div className={`${layout.inModal} ${styles.sections}`}>
    <FrameworkAppActions app={app} settings={settings} stale={stale} themeRequest={themeRequest}
      onDeleted={() => { requestAgentAppList(); navigate('/') }} />
  </div>
}
