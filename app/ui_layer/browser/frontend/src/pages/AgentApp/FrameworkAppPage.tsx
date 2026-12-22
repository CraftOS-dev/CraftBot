import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { AlertCircle, Loader2, RefreshCw } from 'lucide-react'
import { CraftBotMascot } from '@mascot'
import { Button } from '../../components/ui/Button'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import { RESOURCES, resourceSync } from '../../store/resources'
import { frameworkAppKey, receiveBuildFeed, receiveFrameworkAttachment } from '../../store/slices/agentAppSlice'
import { FrameworkAppControls } from '../../features/agentApps/FrameworkAppControls'
import { FrameworkRequestFeedback, useFrameworkRequests } from '../../features/agentApps/FrameworkRequestFeedback'
import { frameUrl, frameworkFrameId, keepsFrame, removeIframe } from '../../features/agentApps/frameHost'
import { useRelayReach } from '../../features/agentApps/useRelayReach'
import { usePersistentAppFrame } from '../../features/agentApps/useAgentAppFrame'
import { frameworkRequest, type FrameworkAttachment } from '../../features/agentApps/frameworkApi'
import { BuildCheckpoints, waitingForPerson } from '../../features/agentApps/BuildCheckpoints'
import { AgentAppWorkspace } from './AgentAppWorkspace'
import { ConstructionDock } from './ConstructionDock'
import { frameworkSessionIdentity } from '../../features/agentApps/frameworkIdentity'
import { selectOpenQuestionSets } from '../../store/selectors/messages'
import type { AgentAppBuildEvent, BuildSnapshot, FrameworkRegistryApp } from '../../types'
import surface from '../../features/agentApps/AgentAppSurface.module.css'
import styles from './FrameworkAppPage.module.css'

const errors = {
  stopped: 'registry.view.stopped', missing: 'registry.view.missing', unreachable: 'registry.view.unreachable',
  not_registered: 'registry.view.notRegistered', identity_changed: 'registry.view.identityChanged',
  separate_view: 'registry.view.separateView', query_failed: 'registry.view.failed',
} as const
const NO_BUILD_EVENTS: AgentAppBuildEvent[] = []

function usableFrameUrl(value: string, remoteOrigin?: string): string | null {
  try {
    const url = new URL(frameUrl(value))
    if (!(remoteOrigin ? ['http:', 'https:'].includes(url.protocol) && url.origin === new URL(frameUrl(remoteOrigin)).origin
      : url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname))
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

export function FrameworkView({ path, appId, blocked = false, moving = false }: { path: string; appId: string; panel?: boolean; blocked?: boolean; moving?: boolean }) {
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

  // The view comes straight from the app list the sidebar already holds, so an
  // app shows the moment it is picked. A status probe that missed its answer
  // window (`unreachable`) still shows it, without comment: see keepsFrame.
  // Only an app connected by URL can be reachable where its relay is not: a
  // local app is on the same machine as its relay.
  const relayed = useRelayReach(app?.connection ? app.viewUrl : null, frameAttempt)
  const address = app && keepsFrame(app.status) && !app.separateView && relayed !== null ? appAddress(app, relayed) : null
  // The relay is on this machine, whichever host the app itself is on.
  const url = address ? usableFrameUrl(address, relayed && app?.viewUrl ? undefined : app?.connection?.origin) : null
  const code = !path || !appId ? 'not_registered'
    : !listed ? (listFailed ? 'query_failed' : null)
    : !app ? (replaced ? 'identity_changed' : 'not_registered')
    : app.separateView ? 'separate_view'
    : app.status === 'stopped' || app.status === 'missing' ? app.status
    : !url && relayed !== null ? 'unreachable' : null
  const message = code ? t(errors[code]) : null
  const framed = url && !message && !busy ? url : null
  const name = app?.name || t('registry.view.title')
  const retry = () => { removeIframe(frameworkFrameId(path, appId)); setFrameAttempt(value => value + 1); resourceSync.refresh(RESOURCES.agentAppsList) }

  return <section className={surface.surface} aria-label={t('registry.view.title')} style={blocked ? { pointerEvents: 'none' } : undefined}>
    <FrameworkRequestFeedback name={name} state={requests} remote={!!app?.connection} />
    {framed && !connected && <div className={styles.connectionNotice} role="status">{t('registry.disconnected')}</div>}
    {framed ? <FrameworkFrame key={`${framed}:${frameAttempt}`} id={frameworkFrameId(path, appId)} url={framed} name={name} blocked={blocked || requests.open} moving={moving} retry={retry} />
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

export function FrameworkAppPage() {
  const [params] = useSearchParams()
  const path = params.get('path') || '', appId = params.get('id') || ''
  return <FrameworkWorkspace key={JSON.stringify([path, appId])} path={path} appId={appId} />
}

/** Creation already owns its conversation, before the registry knows the app. */
export function FrameworkSessionPage({ sessionId }: { sessionId: string }) {
  const session = useAppSelector(state => state.sessions.sessions.find(item => item.id === sessionId))
  const identity = frameworkSessionIdentity(session?.agentAppFrameworkKey)
  return <FrameworkWorkspace key={sessionId} path={identity?.path || ''} appId={identity?.appId || ''} knownSessionId={sessionId} />
}

function FrameworkWorkspace({ path, appId, knownSessionId }: { path: string; appId: string; knownSessionId?: string }) {
  const { t } = useTranslation('agentapp')
  const dispatch = useAppDispatch()
  const connected = useAppSelector(state => state.connection.connected)
  const attachedSessionId = useAppSelector(state => state.agentApp.frameworkSessions[frameworkAppKey(path, appId)])
  const requestedSessionId = knownSessionId || attachedSessionId
  const session = useAppSelector(state => state.sessions.sessions.find(item => {
    if (requestedSessionId) return item.id === requestedSessionId
    const identity = frameworkSessionIdentity(item.agentAppFrameworkKey)
    return identity?.path === path && identity?.appId === appId
  }))
  const sessionId = requestedSessionId || session?.id
  const app = useAppSelector(state => state.agentApp.framework.apps.find(item => item.path === path && item.id === appId))
  const todos = useAppSelector(state => state.agentApp.todos[`framework-build:${sessionId}`]) ?? session?.agentAppBuild?.todos
  const building = session?.agentAppFrameworkPending || session?.agentAppBuild?.building
  const feed = useAppSelector(state => state.agentApp.buildFeeds[`framework-build:${sessionId}`])
  // A build also stops for the person with a question in its chat (the
  // importer asks there which route to take). That question is what the build
  // waits on, so the build view says so and opens the chat on it.
  const question = useAppSelector(state => (sessionId ? selectOpenQuestionSets(state, sessionId)[0] : undefined))
  const asking = building ? question?.messageId : undefined
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  // The build so far, on opening it and after a reconnect (rows sent while
  // disconnected are not replayed by the socket); new rows arrive live.
  useEffect(() => {
    if (!building || !sessionId || !connected) return
    let active = true
    void frameworkRequest<{ events: AgentAppBuildEvent[]; snapshot: BuildSnapshot | null }>({ operation: 'build_feed', sessionId })
      .then(value => { if (active) dispatch(receiveBuildFeed({ projectId: `framework-build:${sessionId}`, ...value })) })
      .catch(() => { /* the live rows still arrive; the replay is best effort */ })
    return () => { active = false }
  }, [building, sessionId, connected, dispatch])

  useEffect(() => {
    if (knownSessionId || attachedSessionId || !connected || !path || !appId) return
    let active = true
    // Reuse the host's app conversation. Attaching does not start an agent turn
    // or grant permission for app-initiated tasks. Defer for StrictMode cleanup.
    const timer = window.setTimeout(() => {
      setError('')
      void frameworkRequest<FrameworkAttachment>({ operation: 'attach', path, appId }).then(value => {
        if (!active) return
        if (value.path !== path || value.appId !== appId || !value.sessionId) throw new Error(t('registry.view.chatFailed'))
        dispatch(receiveFrameworkAttachment(value))
      }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : String(reason)) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [path, appId, knownSessionId, attachedSessionId, connected, attempt, t, dispatch])

  const fallback = path && appId ? <div className={surface.state} role={error ? 'alert' : 'status'}>
    <p>{error ? t('registry.view.chatFailed') : t(connected ? 'registry.view.chatLoading' : 'registry.disconnected')}</p>
    {error && <><p>{error}</p><Button variant="secondary" disabled={!connected} onClick={() => setAttempt(value => value + 1)}>{t('registry.view.retry')}</Button></>}
  </div> : undefined
  return <AgentAppWorkspace sessionId={sessionId} appFrameId={path && appId ? frameworkFrameId(path, appId) : undefined} chatFallback={fallback} revealChat={asking}>
    {moving => building && sessionId && waitingForPerson(session?.agentAppBuild?.checkpoint)
      // The build stopped for the person: its questions or the requirements, here.
      ? <BuildCheckpoints sessionId={sessionId} />
      : building ? <ConstructionDock project={{ name: app?.name || session?.title || t('registry.view.title'), status: 'creating' }}
      todos={todos} events={feed?.events ?? NO_BUILD_EVENTS} snapshot={feed?.snapshot ?? null}
      activity={session?.agentAppBuild?.verifying ? t('registry.view.verifying') : asking ? t('construction.stage.questions') : undefined} />
      : <FrameworkView path={path} appId={appId} moving={moving} />}
  </AgentAppWorkspace>
}
