import { useCallback, useEffect, useState } from 'react'
import { useAppSelector } from '../../../store/hooks'
import type { FrameworkRegistryApp } from '../../../types'
import { frameworkRequest } from '../frameworkApi'
import { frameworkKey } from '../frameworkIdentity'

/** How a command of an app acts: it only reads, it changes the app at once,
 *  the app holds it until the person approves, or the agent asks first. */
export type CommandKind = 'read' | 'change' | 'propose' | 'ask'

interface AppCommand {
  name: string
  description: string
  kind: CommandKind
  params: { name: string; required: boolean; description: string }[]
}

/** One module of an app with its commands. */
export interface AppCommandGroup { name: string; summary: string; commands: AppCommand[] }

export interface AppCheck {
  ok: boolean
  at: string
  steps: { name: string; state: 'passed' | 'failed' | 'unchecked'; detail: string }[]
}

/** The app's facts (app/agent_app/framework_app_info.py). An absent one is
 *  unknown. Most come at once; what only the framework and the running app can
 *  tell (its versions, data size and safety check) follows. */
interface AppInfo {
  framework?: string | null
  protocol?: string | null
  adapter?: string | null
  address?: string | null
  transports?: string[]
  about?: string
  version?: string | null
  builtFor?: string | null
  /** The adapter CraftBot ships, when it is newer than the app's. */
  adapterUpdate?: string | null
  startedAt?: string | null
  dataBytes?: number | null
  check?: AppCheck | null
  signIn?: string | null
  integrations?: { id: string; name: string }[]
  interface?: string | null
  blueprint?: string | null
  pocketbase?: string | null
  source?: { kind?: string | null; url?: string | null }
  installedAt?: string | null
  codeLocked?: boolean
  path?: string
  manual?: string | null
  /** Connected by URL: who CraftBot is signed in as, and until when. */
  account?: string | null
  accessUntil?: string | null
}

interface Known { info?: AppInfo; live?: AppInfo; commands?: AppCommandGroup[] }

// What was read last of each app shows at once when its Info opens again,
// while it is read anew.
const known = new Map<string, Known>()

/**
 * What there is to know about an app. Its files are read as soon as the panel
 * shows, so its Info is there when it opens; what takes a moment is read once
 * it is `wanted`.
 */
export function useAppInfo(app: FrameworkRegistryApp, visible: boolean, wanted: boolean) {
  const { path, id, status } = app
  const remote = !!app.connection
  const key = frameworkKey(path, id)
  const connected = useAppSelector(state => state.connection.connected)
  const [value, setValue] = useState<Known>(() => known.get(key) ?? {})
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const receive = useCallback((part: Known) => {
    const next = { ...known.get(key), ...part }
    known.set(key, next)
    setValue(next)
  }, [key])
  const read = useCallback(<T,>(operation: string, part: (value: T) => Known) => {
    let active = true
    frameworkRequest<T>({ operation, path, appId: id })
      .then(result => { if (active) receive(part(result)) })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : String(reason)) })
    return () => { active = false }
  }, [path, id, receive])
  const ready = visible && connected && status !== 'missing'
  useEffect(() => {
    if (!ready) return
    setError('')
    return read<AppInfo>('info', info => ({ info }))
  }, [ready, status, attempt, read])
  // An app connected by URL is asked for its commands over the network.
  const wantsCommands = ready && (wanted || !remote)
  useEffect(() => {
    if (wantsCommands) return read<AppCommandGroup[]>('commands', commands => ({ commands }))
  }, [wantsCommands, status, attempt, read])
  const wantsLive = ready && wanted
  useEffect(() => {
    if (wantsLive) return read<AppInfo>('live_info', live => ({ live }))
  }, [wantsLive, status, attempt, read])
  return {
    info: { ...value.info, ...value.live } as AppInfo,
    /** Still on their way: the app's own facts, and what takes a moment. */
    loading: !value.info && !error,
    loadingLive: !value.live && !error,
    /** Undefined until they are read. */
    commands: value.commands ?? (error ? [] : undefined),
    error,
    /** What an action on the app changed, before it is read anew. */
    setLive: (part: AppInfo) => receive({ live: { ...known.get(key)?.live, ...part } }),
    reload: () => setAttempt(count => count + 1),
  }
}
