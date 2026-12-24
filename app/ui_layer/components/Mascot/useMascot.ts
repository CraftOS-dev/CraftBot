import { useRef, type RefObject } from 'react'
import { useMascotAgent } from './agentContext'
import { useMascotBehavior } from './useMascotBehavior'
import { useCursorEyeTracking } from './useCursorEyeTracking'
import { getPose } from './poses'
import type { ReactionKind } from './mascotEngine'
import type { MascotState } from './types'

// The one behavior implementation behind every live mascot: the ones that
// wander (DraftMascot: the New Chat hero, the Agent App build view) and the
// one beside the agent's last message (StandingMascot).
// It binds the agent snapshot from MascotAgentContext to the engine
// (useMascotBehavior) and the cursor eye tracking. Surfaces differ only by
// the options below; the rules (when to sleep, how long a reaction holds,
// when the eyes follow the cursor) are the engine's, everywhere.
//
// Usage: attach `wanderRef` to the element that moves (transform-origin
// near the feet), call `handleClick` from its click handler, and spread
// `mascotProps` onto <CraftBotMascot> together with a size.

export interface MascotOptions {
  /** How far (px) the body may drift either side of where it starts.
   *  0 keeps it in place. */
  maxAmplitude: number
  /** The middle of that drift, from where the body starts. Default 0. */
  driftMiddle?: number
  /** false: never show the sleeping pose; the mascot stays awake whatever
   *  the agent does. Default true. */
  sleeps?: boolean
  /** true: play the exit dive. The host unmounts the mascot
   *  LEAVE_DURATION_MS later. */
  leaving?: boolean
  /** true: the body does not move (no hops, beacons, jumps or exit dive). */
  still?: boolean
  /** true: it jumps in place. Default: while its agent waits for the user. */
  jumps?: boolean
  /** true: it has no center to go back to; it jumps and sleeps where it is. */
  roams?: boolean
  /** true: the user is at it. It is awake, faces the cursor and looks at it. */
  attends?: boolean
  /** true: a hand has it; its feet do not touch the ground. */
  lifted?: boolean
}

export interface MascotBinding {
  wanderRef: RefObject<HTMLDivElement>
  handleClick: () => void
  /** Where the body stands (px from where it started), or lands. */
  position: number
  /** Go and stand where it started. */
  goHome: () => void
  /** What the user calls it. */
  name: string
  /** Spread onto <CraftBotMascot> along with its size. */
  mascotProps: {
    state: MascotState
    facing: 'left' | 'right'
    reaction: ReactionKind | null
    beacon: boolean
    completedCount: number
    eyeGroupRef: RefObject<SVGGElement>
  }
}

export function useMascot({
  maxAmplitude,
  driftMiddle,
  sleeps = true,
  leaving = false,
  still = false,
  jumps,
  roams = false,
  attends = false,
  lifted = false,
}: MascotOptions): MascotBinding {
  const agent = useMascotAgent()

  // Sleeping states: idle (30 minutes of agent idleness), stopped, error.
  // Only idle can be woken by a click; the others stay asleep. With the user
  // at it, it is awake whatever its agent does.
  const awake = !sleeps || attends
  const asleep = !awake && getPose(agent.state).sleeping

  const behavior = useMascotBehavior({
    isActive: !asleep,
    isAsleep: !awake && agent.state === 'idle',
    maxAmplitude,
    driftMiddle,
    onWakeFromSleep: agent.resetIdleTimer,
    successTaskCount: agent.successTaskCount,
    abortedTaskCount: agent.abortedTaskCount,
    isWaiting: jumps ?? agent.state === 'waiting',
    isLeaving: leaving,
    still,
    roams,
    attends,
    lifted,
  })

  // The hook writes the eye group's transform attribute directly (no React
  // state churn). It runs while the user is at it, and during the 'track'
  // idle mode the engine cycles into; the rest of the time the eyes blink or
  // stay closed.
  const eyeGroupRef = useRef<SVGGElement>(null)
  useCursorEyeTracking(behavior.wanderRef, eyeGroupRef, {
    enabled: behavior.isEyeTracking || attends,
    onTurn: attends ? behavior.face : undefined,
  })

  return {
    wanderRef: behavior.wanderRef,
    handleClick: behavior.handleClick,
    position: behavior.position,
    goHome: behavior.goHome,
    name: agent.name,
    mascotProps: {
      // One that is awake shows the awake pose for sleeping states too.
      state: awake && getPose(agent.state).sleeping ? 'resting' : agent.state,
      facing: behavior.facing,
      reaction: behavior.reaction,
      beacon: behavior.beacon,
      completedCount: agent.completedCount,
      eyeGroupRef,
    },
  }
}
