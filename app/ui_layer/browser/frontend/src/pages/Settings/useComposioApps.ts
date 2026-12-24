import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import type { AppEvent, Trigger, TriggerAccess } from './useComposioTriggers'

/** How an app signs in; `own_app`: the user first adds their own OAuth app for it in Composio. */
export type SignInKind = 'none' | 'browser' | 'own_app' | 'key'

export interface ComposioApp {
  slug: string
  name: string
  category: string
  signIn: SignInKind
  /** How many kinds of events a trigger can watch for. */
  events: number
}

export interface AppAccount {
  id: string
  /** The nickname. */
  name?: string
  /** Who is signed in, when Composio says. */
  user?: string
  default?: boolean
  /** Set when the account stopped working, e.g. "expired". */
  status?: string
}

export interface AppConnection {
  app: string
  status: 'connected' | 'expired' | 'not_connected' | 'waiting' | 'unknown'
  accounts?: AppAccount[]
  error?: string
}

export interface ComposioReply {
  request_id: string
  success: boolean
  error?: string
  /** Composio itself no longer accepts the account. */
  signed_out?: boolean
  apps?: [string, string, string, SignInKind, number, number][]
  remembered?: string[]
  logo_url?: string
  connections?: AppConnection[]
  connection?: AppConnection
  link?: string
  access?: TriggerAccess
  triggers?: Trigger[]
  events?: AppEvent[]
}

export type AskComposio = (action: string, payload?: Record<string, unknown>) => Promise<ComposioReply>

interface Catalog {
  apps: ComposioApp[]
  logoUrl: string
}

const REPLY_TIMEOUT = 90_000
const POLL_EVERY = 4_000
/** Composio's sign-in links stop working after a few minutes. */
const SIGN_IN_LIMIT = 10 * 60_000
/** The most used apps come first in the catalog; their state is read at once. */
const FIRST_APPS = 60

// The app list is the same for every account and rarely changes: reopening
// the page shows it at once.
let cachedCatalog: Catalog | null = null

/** Whether the user has an account of the app, working or not. */
export const hasAccounts = (connection?: AppConnection) => connection?.status === 'connected' || connection?.status === 'expired'

/** The apps of one Composio account: the catalog, each app's connection, and the sign-ins under way. */
export function useComposioApps(account: string, on: {
  connected: (app: string) => void
  ranOut: (app: string) => void
  timedOut: string
}) {
  const { send, onMessage, isConnected } = useSettingsWebSocket()
  const [catalog, setCatalog] = useState<Catalog | null>(cachedCatalog)
  const [connections, setConnections] = useState<Record<string, AppConnection>>({})
  /** app → its sign-in link, while the user is signing in. */
  const [waiting, setWaiting] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [problem, setProblem] = useState<{ text: string; signedOut: boolean } | null>(null)

  const pending = useRef(new Map<string, (reply: ComposioReply) => void>())
  const asked = useRef(new Set<string>())
  const events = useRef(on)
  useEffect(() => { events.current = on })

  useEffect(() => {
    const requests = pending.current
    const stop = onMessage('composio_apps_result', data => {
      const reply = data as ComposioReply
      requests.get(reply.request_id)?.(reply)
    })
    return () => {
      stop()
      // Leaving the page: nothing answers these any more.
      requests.forEach((finish, id) => finish({ request_id: id, success: false }))
    }
  }, [onMessage])

  /** Send one request; always resolves, with `success: false` when no answer comes. */
  const ask = useCallback((action: string, payload: Record<string, unknown> = {}) => new Promise<ComposioReply>(resolve => {
    const id = crypto.randomUUID()
    const finish = (reply: ComposioReply) => {
      clearTimeout(timer)
      pending.current.delete(id)
      resolve(reply)
    }
    const timer = setTimeout(() => finish({ request_id: id, success: false, error: events.current.timedOut }), REPLY_TIMEOUT)
    pending.current.set(id, finish)
    send('composio_apps', { action, account, request_id: id, ...payload })
  }), [account, send])

  const put = useCallback((found: AppConnection[]) => {
    setConnections(previous => ({ ...previous, ...Object.fromEntries(found.map(c => [c.app, c])) }))
  }, [])

  // Answers for an account that is no longer shown are dropped.
  const shown = useRef(account)
  shown.current = account

  const fail = useCallback((reply: ComposioReply) => {
    setProblem(reply.error ? { text: reply.error, signedOut: !!reply.signed_out } : null)
  }, [])

  /** Read the state of apps not read yet. */
  const check = useCallback(async (apps: string[]) => {
    const fresh = apps.filter(app => !asked.current.has(app))
    if (!fresh.length) return
    fresh.forEach(app => asked.current.add(app))
    const reply = await ask('status', { apps: fresh })
    if (shown.current !== account) return
    if (reply.success) {
      put(reply.connections ?? [])
    } else {
      fresh.forEach(app => asked.current.delete(app))
      fail(reply)
    }
  }, [account, ask, fail, put])

  const loads = useRef(0)

  const load = useCallback(async () => {
    const turn = ++loads.current
    setLoading(true)
    setProblem(null)
    asked.current.clear()
    const reply = await ask('catalog')
    if (loads.current !== turn) return
    if (reply.success && reply.apps) {
      const apps = reply.apps.map(([slug, name, category, signIn, , events]) => ({ slug, name, category, signIn, events }))
      cachedCatalog = { apps, logoUrl: reply.logo_url ?? '' }
      setCatalog(cachedCatalog)
      const first = apps.slice(0, FIRST_APPS).filter(app => app.signIn !== 'none').map(app => app.slug)
      await check([...new Set([...(reply.remembered ?? []), ...first])])
    } else {
      fail(reply)
    }
    if (loads.current === turn) setLoading(false)
  }, [ask, check, fail])

  /** app → when its sign-in was opened. */
  const since = useRef(new Map<string, number>())

  useEffect(() => {
    since.current.clear()
    setConnections({})
    setWaiting({})
  }, [account])

  useEffect(() => {
    if (isConnected) void load()
  }, [load, isConnected])

  // ── Signing in to an app ──

  const stopWaiting = useCallback((app: string) => {
    since.current.delete(app)
    setWaiting(({ [app]: _done, ...rest }) => rest)
  }, [])

  /** Open a sign-in. Resolves with its link, or with why there is none. */
  const connect = useCallback(async (app: string, another: boolean) => {
    const reply = await ask('connect', { app, another })
    if (!reply.success) return { link: '', error: reply.error ?? '' }
    if (shown.current !== account) return { link: reply.link ?? '', error: '' }
    if (reply.link) {
      since.current.set(app, Date.now())
      setWaiting(previous => ({ ...previous, [app]: reply.link! }))
    } else if (reply.connection) {
      put([reply.connection])
    }
    return { link: reply.link ?? '', error: '' }
  }, [account, ask, put])

  const waitingApps = useMemo(() => Object.keys(waiting), [waiting])
  useEffect(() => {
    if (!waitingApps.length || !isConnected) return
    const busy = new Set<string>()
    const poll = () => waitingApps.forEach(async app => {
      if (busy.has(app)) return
      if (Date.now() - (since.current.get(app) ?? 0) > SIGN_IN_LIMIT) {
        stopWaiting(app)
        events.current.ranOut(app)
        return
      }
      busy.add(app)
      const reply = await ask('sign_in_state', { app })
      busy.delete(app)
      if (shown.current !== account || !since.current.has(app)) return
      if (reply.success && reply.connection?.status === 'connected') {
        put([reply.connection])
        stopWaiting(app)
        events.current.connected(app)
      }
    })
    const timer = setInterval(poll, POLL_EVERY)
    // Back from the sign-in tab: browsers slow timers down in a hidden page.
    window.addEventListener('focus', poll)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', poll)
    }
  }, [account, ask, isConnected, put, stopWaiting, waitingApps])

  // ── Changing an account ──

  const change = useCallback(async (action: 'rename' | 'disconnect', app: string, payload: Record<string, unknown>) => {
    const reply = await ask(action, { app, ...payload })
    if (shown.current === account && reply.connection) put([reply.connection])
    return { done: reply.success, error: reply.error ?? '' }
  }, [account, ask, put])

  return {
    ask,
    catalog,
    connections,
    waiting,
    loading,
    problem,
    isConnected,
    check,
    reload: load,
    connect,
    stopWaiting,
    rename: (app: string, id: string, nickname: string) => change('rename', app, { app_account: id, nickname }),
    disconnect: (app: string, id: string) => change('disconnect', app, { app_account: id }),
  }
}
