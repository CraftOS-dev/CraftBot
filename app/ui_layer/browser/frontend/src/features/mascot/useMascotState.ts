import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { MascotState, MascotStateSnapshot } from '@mascot'
import { useAppSelector } from '../../store/hooks'
import { selectActivityOverview } from '../../store/selectors/activity'
import { selectAgentName } from '../../store/selectors/agent'
import { selectConnected } from '../../store/selectors/connection'
import { selectLatestMessage } from '../../store/selectors/messages'
import { useDerivedAgentState } from '../../hooks/useDerivedAgentState'

// How long the agent must stay continuously idle before the mascot transitions
// from the "resting" pose (awake but quiet) into the full sleeping pose.
const IDLE_TO_SLEEP_MS = 30 * 60 * 1000

// Coarse re-render interval used to re-evaluate the idle threshold while
// the agent is idle. One minute is plenty — the 30-min gate doesn't need
// frame-accurate timing, and we don't want to wake React up every second.
const IDLE_TICK_MS = 60_000

// Bridges the browser app's agent status signals into the mascot's
// vocabulary. It lives in the frontend (the shared mascot module never reads
// this store); MascotAgentProvider runs it once and hands the snapshot to
// every mascot on screen. Another host (a CLI mascot) would build the same
// MascotStateSnapshot from its own state.
export function useMascotState(): MascotStateSnapshot {
  // Cheap cross-session summary: in-progress items + counts, no global sort.
  const activity = useAppSelector(selectActivityOverview)
  const lastMessage = useAppSelector(selectLatestMessage)
  const connected = useAppSelector(selectConnected)
  const agentState = useDerivedAgentState({ activity, lastMessage, connected })
  const name = useAppSelector(selectAgentName)

  // Compute the "raw" snapshot — the state the agent's signals point to,
  // before the sleep-delay rule kicks in. If raw state is 'idle', the
  // gating logic below decides whether to surface it as 'idle' (sleeping)
  // or 'resting' (awake-but-quiet).
  const raw = useMemo(() => {
    // Running and paused items are always in `live`.
    const hasRunningAction = activity.live
      .some(a => a.itemType === 'action' && a.status === 'running')

    const completedCount = activity.completedActions

    const abortedTaskCount = activity.abortedItems

    const hasPaused = activity.live.some(a => a.status === 'paused')

    // Priority resolution: error > waiting > paused > working/thinking > idle.
    let rawState: MascotState
    if (agentState === 'error') {
      rawState = 'error'
    } else if (agentState === 'waiting') {
      rawState = 'waiting'
    } else if (hasPaused) {
      rawState = 'paused'
    } else if (agentState === 'working') {
      rawState = hasRunningAction ? 'working' : 'thinking'
    } else if (agentState === 'thinking') {
      rawState = 'thinking'
    } else {
      rawState = 'idle'
    }

    return { rawState, completedCount, abortedTaskCount }
  }, [activity, agentState])

  // With per-task lifecycle events gone, a "successful run" is the agent
  // transitioning from busy (working/thinking) to quiet (idle/resting) with
  // no new aborted items. Tracked as a monotonically rising counter so the
  // behavior hook's rising-edge detection keeps working unchanged.
  const [successTaskCount, setSuccessTaskCount] = useState(0)
  const prevBusyRef = useRef(false)
  const prevAbortedRef = useRef(raw.abortedTaskCount)
  useEffect(() => {
    const busy = raw.rawState === 'working' || raw.rawState === 'thinking'
    if (prevBusyRef.current && !busy && raw.rawState !== 'error' && raw.rawState !== 'waiting') {
      if (raw.abortedTaskCount === prevAbortedRef.current) {
        setSuccessTaskCount(c => c + 1)
      }
    }
    prevBusyRef.current = busy
    prevAbortedRef.current = raw.abortedTaskCount
  }, [raw.rawState, raw.abortedTaskCount])

  // Timestamp of when the agent most recently became idle. Reset whenever
  // the raw state moves to anything non-idle. Kept in a ref so it survives
  // re-renders without forcing them.
  const idleStartRef = useRef<number | null>(null)

  // Tick counter — bumped on a coarse interval while idle so the memo
  // re-evaluates and can flip raw 'idle' → resolved 'idle' once the
  // 30-minute threshold passes.
  const [tick, setTick] = useState(0)

  useEffect(() => {
    if (raw.rawState === 'idle') {
      if (idleStartRef.current === null) {
        idleStartRef.current = Date.now()
      }
    } else {
      // Any non-idle state resets the timer so a brief flash of activity
      // restarts the 30-minute window from scratch.
      idleStartRef.current = null
    }
  }, [raw.rawState])

  useEffect(() => {
    if (raw.rawState !== 'idle') return
    const id = window.setInterval(() => setTick(t => t + 1), IDLE_TICK_MS)
    return () => window.clearInterval(id)
  }, [raw.rawState])

  // Resolve the public state: if raw is 'idle', gate it on the elapsed
  // idle duration. Non-idle states pass through unchanged.
  const state: MascotState = useMemo(() => {
    if (raw.rawState !== 'idle') return raw.rawState
    const startedAt = idleStartRef.current
    if (startedAt === null) return 'resting'
    const elapsed = Date.now() - startedAt
    return elapsed >= IDLE_TO_SLEEP_MS ? 'idle' : 'resting'
    // `tick` is intentionally in the dep list — it's the trigger that lets
    // this memo re-run when the 30-min mark passes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [raw.rawState, tick])

  // Push the idle-start timestamp to now and bump the tick so the
  // state-resolution memo re-runs and re-evaluates. If the mascot was
  // sleeping ('idle'), this drops it back into 'resting' immediately.
  const resetIdleTimer = useCallback(() => {
    idleStartRef.current = Date.now()
    setTick(t => t + 1)
  }, [])

  // Memoized: the snapshot is a context value, and a fresh object on every
  // render would re-render every mascot even when nothing changed.
  return useMemo(() => ({
    name,
    state,
    completedCount: raw.completedCount,
    successTaskCount,
    abortedTaskCount: raw.abortedTaskCount,
    resetIdleTimer,
  }), [name, state, raw.completedCount, successTaskCount, raw.abortedTaskCount, resetIdleTimer])
}
