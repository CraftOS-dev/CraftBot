import { useCallback, useEffect, useRef, useState } from 'react'
import type { AskComposio, ComposioReply } from './useComposioApps'

export interface TriggerAccess {
  status: 'on' | 'off' | 'waiting' | 'ran_out'
  /** While waiting: Composio's approval page, and the code it has to show. */
  link?: string
  code?: string
  /** Composio stopped accepting the approval; the triggers are kept. */
  lost?: boolean
}

export interface Trigger {
  id: string
  app: string
  event: string
  name: string
  app_account?: string
  /** What the agent does each time; without it, it tells the user. */
  instructions?: string
  settings?: Record<string, unknown>
  /** Why Composio no longer runs it. */
  problem?: string
}

export interface EventSetting {
  key: string
  label: string
  type: string
  required?: boolean
  help?: string
  default?: unknown
  options?: (string | number)[]
  example?: unknown
}

export interface AppEvent {
  event: string
  name: string
  description?: string
  settings: EventSetting[]
}

export interface NewTrigger {
  event: string
  app_account: string
  instructions: string
  settings: Record<string, unknown>
}

const POLL_EVERY = 4_000

/** The triggers of one Composio account, and the approval they need. */
export function useComposioTriggers(account: string, ask: AskComposio, isConnected: boolean, on: {
  allowed: () => void
  ranOut: () => void
}) {
  const [access, setAccess] = useState<TriggerAccess | null>(null)
  const [triggers, setTriggers] = useState<Trigger[]>([])
  /** Why the triggers could not be read. */
  const [problem, setProblem] = useState('')

  const events = useRef(on)
  useEffect(() => { events.current = on })
  const shown = useRef(account)
  shown.current = account

  const take = useCallback((reply: ComposioReply) => {
    if (shown.current !== account || !reply.success) return
    setProblem('')
    if (reply.access) setAccess(reply.access.status === 'ran_out' ? { status: 'off' } : reply.access)
    if (reply.triggers) setTriggers(reply.triggers)
  }, [account])

  const load = useCallback(async () => {
    const reply = await ask('triggers')
    take(reply)
    if (!reply.success && shown.current === account) setProblem(reply.error ?? '')
  }, [account, ask, take])

  useEffect(() => {
    setAccess(null)
    setTriggers([])
    setProblem('')
  }, [account])

  const waiting = access?.status === 'waiting'
  useEffect(() => {
    if (!isConnected || waiting) return
    void load()
    // Triggers also change from the chat and from other open pages.
    const refresh = () => { void load() }
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [load, isConnected, waiting])

  useEffect(() => {
    if (!waiting || !isConnected) return
    let busy = false
    let done = false
    const poll = async () => {
      if (busy) return
      busy = true
      const reply = await ask('triggers')
      busy = false
      if (done) return
      take(reply)
      if (reply.access?.status === 'on') events.current.allowed()
      if (reply.access?.status === 'ran_out') events.current.ranOut()
    }
    const timer = setInterval(poll, POLL_EVERY)
    // Back from the approval tab: browsers slow timers down in a hidden page.
    window.addEventListener('focus', poll)
    return () => {
      done = true
      clearInterval(timer)
      window.removeEventListener('focus', poll)
    }
  }, [ask, isConnected, take, waiting])

  /** Send a change; resolves with why it failed, or ''. */
  const change = useCallback(async (action: string, payload: Record<string, unknown> = {}) => {
    const reply = await ask(action, payload)
    take(reply)
    return reply.success ? '' : reply.error ?? ''
  }, [ask, take])

  return {
    access,
    triggers,
    problem,
    isConnected,
    reload: load,
    turnOn: () => change('triggers_on'),
    stopWaiting: () => change('triggers_cancel'),
    turnOff: () => change('triggers_off'),
    readEvents: useCallback(async (app: string) => {
      const reply = await ask('trigger_events', { app })
      return { events: reply.events ?? [], error: reply.success ? '' : reply.error ?? '' }
    }, [ask]),
    add: (app: string, trigger: NewTrigger) => change('trigger_add', { app, ...trigger }),
    instruct: (id: string, instructions: string) => change('trigger_edit', { trigger_id: id, instructions }),
    restart: (id: string) => change('trigger_restart', { trigger_id: id }),
    remove: (id: string) => change('trigger_delete', { trigger_id: id }),
  }
}

export type ComposioTriggers = ReturnType<typeof useComposioTriggers>
