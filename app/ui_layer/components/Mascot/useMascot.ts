import { useRef, type RefObject } from 'react'
import { useMascotAgent } from './agentContext'
import { useMascotBehavior } from './useMascotBehavior'
import { useCursorEyeTracking } from './useCursorEyeTracking'
import { getPose } from './poses'
import type { ReactionKind } from './mascotEngine'
import type { MascotState } from './types'

// The one behavior implementation behind every live mascot (the dashboard
// Mascot and intro widgets, the New Chat hero, the Agent App build view).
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
  /** false: never show the sleeping pose; the mascot stays awake whatever
   *  the agent does. Default true. */
  sleeps?: boolean
  /** true: play the exit dive. The host unmounts the mascot
   *  LEAVE_DURATION_MS later. */
  leaving?: boolean
  /** true: the body never moves (no hops, beacons, jumps or exit dive). */
  still?: boolean
}

export interface MascotBinding {
  wanderRef: RefObject<HTMLDivElement>
  handleClick: () => void
  /** Side a speech bubble should sit on to stay clear of the stage edges. */
  bubbleSide: 'left' | 'right'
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
  sleeps = true,
  leaving = false,
  still = false,
}: MascotOptions): MascotBinding {
  const agent = useMascotAgent()

  // Sleeping states: idle (30 minutes of agent idleness), stopped, error.
  // Only idle can be woken by a click; the others stay asleep.
  const asleep = sleeps && getPose(agent.state).sleeping

  const behavior = useMascotBehavior({
    isActive: !asleep,
    isAsleep: sleeps && agent.state === 'idle',
    maxAmplitude,
    onWakeFromSleep: agent.resetIdleTimer,
    successTaskCount: agent.successTaskCount,
    abortedTaskCount: agent.abortedTaskCount,
    isWaiting: agent.state === 'waiting',
    isLeaving: leaving,
    still,
  })

  // The hook writes the eye group's transform attribute directly (no React
  // state churn). It runs only during the 'track' idle mode the engine
  // cycles into; the rest of the time the eyes blink or stay closed.
  const eyeGroupRef = useRef<SVGGElement>(null)
  useCursorEyeTracking(behavior.wanderRef, eyeGroupRef, {
    enabled: behavior.isEyeTracking,
    facing: behavior.facing,
  })

  return {
    wanderRef: behavior.wanderRef,
    handleClick: behavior.handleClick,
    bubbleSide: behavior.bubbleSide,
    mascotProps: {
      // A mascot that never sleeps shows the awake pose for sleeping states.
      state: !sleeps && getPose(agent.state).sleeping ? 'resting' : agent.state,
      facing: behavior.facing,
      reaction: behavior.reaction,
      beacon: behavior.beacon,
      completedCount: agent.completedCount,
      eyeGroupRef,
    },
  }
}
