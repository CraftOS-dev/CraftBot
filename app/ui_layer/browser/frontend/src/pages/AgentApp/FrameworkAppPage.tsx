import { useEffect, useState } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { AlertCircle, Box, Loader2, RefreshCw } from 'lucide-react'
import { CraftBotMascot } from '@mascot'
import { Chat } from '../../components/Chat'
import { Button } from '../../components/ui/Button'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import { RESOURCES, resourceSync } from '../../store/resources'
import { frameworkAppKey, receiveBuildFeed } from '../../store/slices/agentAppSlice'
import { AppPanel } from '../../features/agentApps/panel/AppPanel'
import { FrameworkAppControls } from '../../features/agentApps/FrameworkAppControls'
import { FrameworkRequestFeedback, useFrameworkRequests } from '../../features/agentApps/FrameworkRequestFeedback'
import { frameUrl, frameworkFrameId, keepsFrame, removeIframe, setFrameSession } from '../../features/agentApps/frameHost'
import { useRelayReach } from '../../features/agentApps/useRelayReach'
import { usePhoneAppView } from '../../features/agentApps/usePhoneAppView'
import { usePersistentAppFrame } from '../../features/agentApps/useAgentAppFrame'
import { frameworkRequest } from '../../features/agentApps/frameworkApi'
import { BuildCheckpoints, waitingForPerson } from '../../features/agentApps/BuildCheckpoints'
import { AgentAppWorkspace } from './AgentAppWorkspace'
import { ConstructionDock } from './ConstructionDock'
import { frameworkKey, frameworkSessionIdentity, isDraftSession } from '../../features/agentApps/frameworkIdentity'
import { selectOpenQuestionSets } from '../../store/selectors/messages'
import { selectAppBuild, selectSessionById } from '../../store/selectors/sessions'
import { phoneId } from '../../utils/connection'
import type { AgentAppBuildEvent, BuildSnapshot, FrameworkRegistryApp } from '../../types'
import { MobileBar } from '../../components/layout/MobileBar'
import surface from '../../features/agentApps/AgentAppSurface.module.css'
import workspaceStyles from './AgentAppPage.module.css'
import styles from './FrameworkAppPage.module.css'

const errors = {
  stopped: 'registry.view.stopped', missing: 'registry.view.missing', unreachable: 'registry.view.unreachable',
  not_registered: 'registry.view.notRegistered', identity_changed: 'registry.view.identityChanged',
  separate_view: 'registry.view.separateView', query_failed: 'registry.view.failed',
} as const
const NO_BUILD_EVENTS: AgentAppBuildEvent[] = []
const LOCAL_HOSTS = ['127.0.0.1', 'localhost']

function usableFrameUrl(value: string, remoteOrigin?: string): string | null {
  try {
    const url = new URL(frameUrl(value))
    if (!(remoteOrigin ? ['http:', 'https:'].includes(url.protocol) && url.origin === new URL(frameUrl(remoteOrigin)).origin
      : url.protocol === 'http:' && LOCAL_HOSTS.includes(url.hostname))
      || url.username || url.password || url.origin === window.location.origin) return null
    return url.toString()
  } catch { return null }
}

/**
 * Where an app is framed: at CraftBot's relay for it (`viewUrl`), which keeps
 * one address per app. Without a relay, or with one this browser cannot reach,
 * at the app's own address: the list
 * sends `url` only for an app that answered as itself; an unconfirmed local
 * app is at the same address on its port, so a status flip between list
 * refreshes never changes the frame's address.
 */
function appAddress(app: FrameworkRegistryApp, relayed: boolean): string | null {
  if (relayed && app.viewUrl) return app.viewUrl
  if (app.url) return app.url
  return !app.connection && app.port ? `http://127.0.0.1:${app.port}` : null
}

/** Presentation only; the frame host supplies CraftBot's saved theme. */
function FrameworkFrame({ id, url, name, blocked, moving, retry }: { id: string; url: string; name: string; blocked: boolean; moving: boolean; retry: () => void }) {
  const { t } = useTranslation('agentapp')
  const frame = usePersistentAppFrame({ id, url, name, status: 'running' }, true, moving, blocked)
  const loaded = frame.status === 'ready', failed = frame.status === 'unavailable'
  return <div className={surface.view}>
    <div ref={frame.placeholder} className={surface.placeholder} />
    {!loaded && <div className={surface.notice} role="status">
      {failed ? <><AlertCircle size={18} /><span>{t('registry.view.frameFailed')}</span>
        <Button variant="secondary" onClick={retry}>{t('registry.view.retry')}</Button></>
        : <><Loader2 size={18} className={surface.spinner} /><span>{t('registry.view.loading')}</span></>}
    </div>}
  </div>
}

/** An app of the computer, before it shows on this phone: opening it here. */
function PhoneAppState({ view, connected }: { view: ReturnType<typeof usePhoneAppView>; connected: boolean }) {
  const { t } = useTranslation('agentapp')
  const { status, url, open } = view
  const waiting = status === 'opening' || status === 'checking'
  return <div className={surface.state} role={status === 'failed' ? 'alert' : 'status'}>
    {status === 'opening' ? <CraftBotMascot state="launching" size={96} />
      : status === 'checking' ? <Loader2 size={28} className={surface.spinner} /> : <Box size={28} />}
    <p>{t(status === 'opening' ? 'registry.view.openingHere' : status === 'checking' ? 'registry.view.loading'
      : status === 'failed' ? 'registry.view.hereFailed' : status === 'refused' ? 'registry.view.ownWindow' : 'registry.view.onPhone')}</p>
    {status === 'refused' && url ? <Button onClick={() => window.open(url, '_blank')}>{t('registry.view.openWindow')}</Button>
      : !waiting && <Button disabled={!connected} onClick={open}>{t('registry.view.openHere')}</Button>}
  </div>
}

export function FrameworkView({ path, appId, sessionId, blocked = false, moving = false }: {
  path: string
  appId: string
  /** The session beside the app; none on the app's own page. */
  sessionId?: string
  blocked?: boolean
  moving?: boolean
}) {
  const { t } = useTranslation('agentapp')
  const connected = useAppSelector(state => state.connection.connected)
  const listed = useAppSelector(state => state.agentApp.framework.hasSnapshot)
  const listFailed = useAppSelector(state => state.agentApp.framework.status === 'error')
  const app = useAppSelector(state => state.agentApp.framework.apps.find(item => item.path === path && item.id === appId))
  const replaced = useAppSelector(state => state.agentApp.framework.apps.some(item => item.path === path && item.id !== appId))
  const job = useAppSelector(state => state.agentApp.frameworkLifecycle[frameworkAppKey(path, appId)])
  const busy = job?.status === 'running'
  const requests = useFrameworkRequests(path, appId, connected && app?.status === 'running' && !busy)
  const [frameAttempt, setFrameAttempt] = useState(0)
  const beside = sessionId && !isDraftSession(sessionId) ? sessionId : undefined
  useEffect(() => setFrameSession(frameworkFrameId(path, appId), beside), [path, appId, beside])

  // The view comes straight from the app list the sidebar already holds, so an
  // app shows the moment it is picked. A status probe that missed its answer
  // window (`unreachable`) still shows it, without comment: see keepsFrame.
  // Only an app connected by URL can be reachable where its relay is not: a
  // local app is on the same machine as its relay.
  const relayed = useRelayReach(app?.connection ? app.viewUrl : null, frameAttempt)
  // On a phone, an app of the computer is at an address opened for phones.
  const ofComputer = !!phoneId && !!app && !app.connection && !app.separateView && (keepsFrame(app.status) || app.status === 'stopped')
  const phoneView = usePhoneAppView(path, appId, ofComputer)
  const opensHere = ofComputer && (app.status === 'stopped' || phoneView.status !== 'open')
  const address = ofComputer ? phoneView.url
    : app && keepsFrame(app.status) && !app.separateView && relayed !== null ? appAddress(app, relayed) : null
  // The relay is on this machine, whichever host the app itself is on.
  const url = address ? usableFrameUrl(address, ofComputer ? address : relayed && app?.viewUrl ? undefined : app?.connection?.origin) : null
  const code = !path || !appId ? 'not_registered'
    : !listed ? (listFailed ? 'query_failed' : null)
    : !app ? (replaced ? 'identity_changed' : 'not_registered')
    : app.separateView ? 'separate_view'
    : app.status === 'stopped' || app.status === 'missing' ? app.status
    : !url && relayed !== null ? 'unreachable' : null
  const message = code ? t(errors[code]) : null
  const framed = url && !message && !busy && !opensHere ? url : null
  const name = app?.name || t('registry.view.title')
  const retry = () => {
    removeIframe(frameworkFrameId(path, appId))
    setFrameAttempt(value => value + 1)
    if (ofComputer) phoneView.check()
    resourceSync.refresh(RESOURCES.agentAppsList)
  }

  return <section className={surface.surface} aria-label={t('registry.view.title')} style={blocked ? { pointerEvents: 'none' } : undefined}>
    <FrameworkRequestFeedback name={name} state={requests} remote={!!app?.connection} />
    {framed && !connected && <div className={styles.connectionNotice} role="status">{t('registry.disconnected')}</div>}
    {framed ? <FrameworkFrame key={`${framed}:${frameAttempt}`} id={frameworkFrameId(path, appId)} url={framed} name={name} blocked={blocked || requests.open} moving={moving} retry={retry} />
      : opensHere && !busy ? <PhoneAppState view={phoneView} connected={connected} />
      : <div className={surface.state} role={message ? 'alert' : 'status'}>
        {busy && job.operation === 'start' ? <CraftBotMascot state="launching" size={96} />
          : code === 'stopped' ? <CraftBotMascot state="stopped" size={96} />
          : message ? <AlertCircle size={28} /> : connected ? <Loader2 size={28} className={surface.spinner} /> : null}
        <p>
          {busy ? t(job.operation === 'start' ? 'registry.lifecycle.starting' : 'registry.lifecycle.stopping')
            : message || (!connected ? t('registry.disconnected') : t('registry.view.loading'))}
        </p>
        {app && <FrameworkAppControls app={app} />}
        {message && <Button variant="secondary" disabled={!connected || busy} onClick={retry}><RefreshCw size={14} />{t('registry.view.retry')}</Button>}
      </div>}
  </section>
}

/** How the sidebar opens an app with something of its panel on show. */
export interface AppPageState { openTheme?: boolean }

/** An app, for the person: the app itself with its panel beside it. Opening
 *  it starts no session. While it is being built, the build shows instead. */
export function FrameworkAppPage() {
  const [params] = useSearchParams()
  const path = params.get('path') || '', appId = params.get('id') || ''
  const build = useAppSelector(state => selectAppBuild(state, frameworkKey(path, appId)))
  return build ? <FrameworkSessionPage sessionId={build.id} /> : <AppWorkspace key={frameworkKey(path, appId)} path={path} appId={appId} />
}

function AppWorkspace({ path, appId }: { path: string; appId: string }) {
  const { t } = useTranslation('agentapp')
  const location = useLocation()
  const app = useAppSelector(state => state.agentApp.framework.apps.find(item => item.path === path && item.id === appId))
  const themeRequest = (location.state as AppPageState | null)?.openTheme ? location.key : undefined
  return <>
    <MobileBar title={app?.name ?? t('registry.view.title')} />
    <AgentAppWorkspace labels={{ hide: t('panel.hide'), show: t('panel.show') }} reveal={themeRequest}
      panel={visible => app && <AppPanel app={app} visible={visible} themeRequest={themeRequest} />}>
      {moving => <FrameworkView path={path} appId={appId} moving={moving} />}
    </AgentAppWorkspace>
  </>
}

/** The chat of a session that belongs to one app: outputs and the session's
 *  browser open above it, and there is no other app to pick. */
function AppChat({ sessionId, visible, app }: { sessionId: string; visible: boolean; app: { path: string; appId: string } | null }) {
  const { t } = useTranslation('agentapp')
  return <Chat
    sessionId={sessionId}
    placeholder={t('page.chatPlaceholder')}
    panelLayout="stacked"
    panelVisible={visible}
    showAgentApps={false}
    appFrameId={app ? frameworkFrameId(app.path, app.appId) : undefined}
    emptyState={
      <div className={workspaceStyles.chatEmpty}>
        <Box size={20} className={workspaceStyles.chatEmptyIcon} aria-hidden="true" />
        <p className={workspaceStyles.chatEmptyTitle}>{t('page.chatEmptyTitle')}</p>
        <p className={workspaceStyles.chatEmptyBody}>{t('page.chatEmptyBody')}</p>
      </div>
    }
  />
}

/** A session of an app, under Chat & Task: the app, in the place it has on its
 *  own page, and the session's chat where the panel is there. */
export function AppSessionPage({ sessionId, app }: { sessionId: string; app: { path: string; appId: string } }) {
  const { t } = useTranslation('agentapp')
  return <AgentAppWorkspace labels={{ hide: t('page.hideChat'), show: t('page.showChat') }} rememberHidden={false} reveal={sessionId}
    panel={visible => <AppChat sessionId={sessionId} visible={visible} app={app} />}>
    {moving => <FrameworkView path={app.path} appId={app.appId} sessionId={sessionId} moving={moving} />}
  </AgentAppWorkspace>
}

/** An app being built: the build, and the chat its builder works in. It owns
 *  that conversation before the registry knows the app. */
export function FrameworkSessionPage({ sessionId }: { sessionId: string }) {
  const { t } = useTranslation('agentapp')
  const dispatch = useAppDispatch()
  const connected = useAppSelector(state => state.connection.connected)
  const session = useAppSelector(state => selectSessionById(state, sessionId))
  const identity = frameworkSessionIdentity(session?.agentAppFrameworkKey)
  const app = useAppSelector(state => state.agentApp.framework.apps.find(item => item.path === identity?.path && item.id === identity.appId))
  const todos = useAppSelector(state => state.agentApp.todos[`framework-build:${sessionId}`]) ?? session?.agentAppBuild?.todos
  const feed = useAppSelector(state => state.agentApp.buildFeeds[`framework-build:${sessionId}`])
  // A build also stops for the person with a question in its chat (the
  // importer asks there which route to take). That question is what the build
  // waits on, so the build view says so and opens the chat on it.
  const asking = useAppSelector(state => selectOpenQuestionSets(state, sessionId)[0])?.messageId

  // The build so far, on opening it and after a reconnect (rows sent while
  // disconnected are not replayed by the socket); new rows arrive live.
  useEffect(() => {
    if (!connected) return
    let active = true
    void frameworkRequest<{ events: AgentAppBuildEvent[]; snapshot: BuildSnapshot | null }>({ operation: 'build_feed', sessionId })
      .then(value => { if (active) dispatch(receiveBuildFeed({ projectId: `framework-build:${sessionId}`, ...value })) })
      .catch(() => { /* the live rows still arrive; the replay is best effort */ })
    return () => { active = false }
  }, [sessionId, connected, dispatch])

  return <AgentAppWorkspace labels={{ hide: t('page.hideChat'), show: t('page.showChat') }} reveal={asking}
    panel={visible => <AppChat sessionId={sessionId} visible={visible} app={identity} />}>
    {() => waitingForPerson(session?.agentAppBuild?.checkpoint)
      // The build stopped for the person: its questions or the requirements, here.
      ? <BuildCheckpoints sessionId={sessionId} />
      : <ConstructionDock project={{ name: app?.name || session?.title || t('registry.view.title'), status: 'creating' }}
        todos={todos} events={feed?.events ?? NO_BUILD_EVENTS} snapshot={feed?.snapshot ?? null}
        activity={session?.agentAppBuild?.verifying ? t('registry.view.verifying') : asking ? t('construction.stage.questions') : undefined} />}
  </AgentAppWorkspace>
}
