import { useCallback, useEffect, useState } from 'react'
import { useAppSelector } from '../../../store/hooks'
import type { FrameworkRegistryApp } from '../../../types'
import { frameworkRequest } from '../frameworkApi'
import { frameworkKey } from '../frameworkIdentity'

/** How a command of an app acts: it only reads, it changes the app at once,
 *  the app holds it until the person approves, or the agent asks first. */
export type CommandKind = 'read' | 'change' | 'propose' | 'ask'

export interface AppCommand {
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

/** The app's facts (app/agent_app/framework_app_info.py). An absent one is unknown. */
export interface AppInfo {
  framework?: string | null
  protocol?: string | null
  adapter?: string | null
  address?: string | null
  transports: string[]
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

interface Known { info?: AppInfo; commands?: AppCommandGroup[] }

// What was read last of each app shows at once when its Info opens again,
// while it is read anew.
const known = new Map<string, Known>()

/** What there is to know about an app, read while `wanted`. */
export function useAppInfo(app: FrameworkRegistryApp, wanted: boolean) {
  const { path, id, status } = app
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
  useEffect(() => {
    if (!wanted || !connected || status === 'missing') return
    let active = true
    setError('')
    const failed = (reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : String(reason)) }
    void frameworkRequest<AppInfo>({ operation: 'info', path, appId: id }).then(info => { if (active) receive({ info }) }).catch(failed)
    void frameworkRequest<AppCommandGroup[]>({ operation: 'commands', path, appId: id }).then(commands => { if (active) receive({ commands }) }).catch(failed)
    return () => { active = false }
  }, [wanted, connected, status, path, id, attempt, receive])
  return { ...value, error, receive, reload: () => setAttempt(count => count + 1) }
}
