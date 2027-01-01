import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useReducer,
  useRef,
  type RefObject,
} from 'react'
import {
  BEACON_DURATION_MS,
  HAPPY_DURATION_MS,
  HOP_DURATION_MS,
  INITIAL_STATE,
  JUMP_IN_PLACE_DURATION_MS,
  LEAVE_DURATION_MS,
  WANDER_WARMUP_MS,
  buildHopKeyframes,
  buildJumpInPlaceKeyframes,
  buildLanding,
  buildLeaveKeyframes,
  pickIdleCycleDelay,
  pickJumpRest,
  pickPostHopRest,
  prefersReducedMotion,
  readCurrentTranslateX,
  transition,
  type Phase,
  type ReactionKind,
} from './mascotEngine'

export interface BehaviorInputs {
  /** Whether the mascot is free to wander. False while it is asleep.
   *  Clicks still land while inactive, so a sleeping mascot can be woken. */
  isActive: boolean
  /** Whether the mascot is currently in its "needs to be woken" state.
   *  When true, a click also fires `onWakeFromSleep` before reacting. */
  isAsleep: boolean
  /** Maximum X-amplitude the mascot's center can drift from stage
   *  midpoint (computed from stage width + mascot size). 0 keeps it in
   *  place: rest beats still pass, so beacons and eye tracking go on. */
  maxAmplitude: number
  /** The middle of that drift, from where the mascot starts. Default 0. */
  driftMiddle?: number
  /** External wake-up trigger: the agent snapshot's `resetIdleTimer`.
   *  Called on click when the mascot is asleep. */
  onWakeFromSleep: () => void
  /** Monotonic counter — rises by 1 each time a task finishes successfully.
   *  Drives the celebrate (happy) external reaction. */
  successTaskCount?: number
  /** Monotonic counter — rises by 1 each time a task is aborted (status
   *  cancelled or error). Drives the frustrated external reaction. */
  abortedTaskCount?: number
  /** Whether the agent is waiting for a user reply (or, where the host says
   *  so, at work). When true, the mascot is forced into the waitingJump phase
   *  (jumps in place). Reverts to normal idle when this flips back to false. */
  isWaiting?: boolean
  /** When true, plays the exit dive (the 'leaving' phase). The host
   *  unmounts the mascot LEAVE_DURATION_MS later. */
  isLeaving?: boolean
  /** When true, the body never moves: no hops, beacons, jumps or exit
   *  dive. Reactions, blinking and eye tracking still play. It may change at
   *  any time: a hop cut short lands where the body is. */
  still?: boolean
  /** When true, it has no center to go back to: it jumps and sleeps where it
   *  happens to be. */
  roams?: boolean
  /** When true, the user is at it: woken by that, it hops up. */
  attends?: boolean
  /** When true, a hand has it: it does not touch the ground. */
  lifted?: boolean
}

export interface BehaviorOutputs {
  /** Ref to attach to the element that gets the hop animations. */
  wanderRef: RefObject<HTMLDivElement>
  /** Current FSM phase — drives renderer conditional logic. */
  phase: Phase
  /** Visual orientation matching the last hop's direction of travel. */
  facing: 'left' | 'right'
  /** Which reaction visual to render. null when phase !== 'reacting'. */
  reaction: ReactionKind | null
  /** True while a beacon episode plays (phase === 'beacon'). */
  beacon: boolean
  /** True iff the FSM is in 'resting' phase with idleMode === 'track'.
   *  Drives the cursor eye-tracking hook on the consumer side. */
  isEyeTracking: boolean
  /** Onclick callback for the mascot wrapper. */
  handleClick: () => void
  /** Where the body stands (px from where it started), or lands. */
  position: number
  /** Go and stand where it started. */
  goHome: () => void
  /** Go on facing that way. */
  face: (facing: 'left' | 'right') => void
}

/** React integration layer for the mascot FSM. Owns:
 *
 *  - The reducer state (`useReducer` over the pure transition function).
 *  - Refs to the latest input values (so timer callbacks see fresh data).
 *  - The timers that end a phase (wander → WANDER_TICK, beacon →
 *    BEACON_DONE, reaction → REACTION_DONE).
 *  - The body: one effect that plays each phase's motion, always from where
 *    the body is on the screen, so no motion that is cut short snaps.
 *  - The click handler.
 *  - External reaction triggers fed by the success/aborted task counters.
 */
export function useMascotBehavior(inputs: BehaviorInputs): BehaviorOutputs {
  const [state, dispatch] = useReducer(transition, INITIAL_STATE)
  const wanderRef = useRef<HTMLDivElement>(null)

  // The wander timer's callback closes over the drift's range. To make
  // sure resize events propagate into the next-scheduled tick without
  // tearing down the timer every render, mirror it into a ref.
  const { maxAmplitude, driftMiddle = 0 } = inputs
  const driftRef = useRef({ maxAmp: maxAmplitude, middle: driftMiddle })
  useEffect(() => {
    driftRef.current = { maxAmp: maxAmplitude, middle: driftMiddle }
  }, [maxAmplitude, driftMiddle])

  // What callbacks and the body's effect read without depending on it.
  const latest = useRef(inputs)
  latest.current = inputs
  /** Where the body is now, mid-hop too. */
  const whereItIs = useCallback(() => (wanderRef.current ? readCurrentTranslateX(wanderRef.current) : 0), [])
  /** Where it stops to jump or sleep. */
  const spot = useCallback(() => (latest.current.roams ? whereItIs() : 0), [whereItIs])

  // Tracks the phase and beat from the prior render: lets the wander
  // effect distinguish "a rest beat just ended" (hop landed, beacon
  // finished, or a beat passed in place: full random rest) from "we just
  // woke up / reaction ended" (short warmup). Without this distinction
  // the mascot feels sluggish after wake events.
  const prevPhaseRef = useRef<Phase>(INITIAL_STATE.phase)
  const prevBeatRef = useRef(INITIAL_STATE.beat)

  // ─── Sync: external isActive → SET_ACTIVE event ─────────────────────
  // Single source of truth for "should we be wandering" — flows through
  // the FSM rather than being checked in every effect.
  useEffect(() => {
    dispatch({ type: 'SET_ACTIVE', active: inputs.isActive, x: spot() })
  }, [inputs.isActive, spot])

  // ─── Sync: still → STAND event ──────────────────────────────────────
  // Before the browser paints, so whatever the host shows beside the mascot
  // is at the right place at once. (A still mascot whose agent waits stays in
  // waitingJump, where its body does nothing.)
  useLayoutEffect(() => {
    if (inputs.still && !inputs.isWaiting && (state.phase === 'hopping' || state.phase === 'waitingJump')) {
      dispatch({ type: 'STAND', x: whereItIs() })
    }
  }, [inputs.still, inputs.isWaiting, state.phase, whereItIs])

  // ─── Sync: success/aborted task counters → EXTERNAL_REACT ───────────
  // Same pattern as the celebrate-wiggle counter in CraftBotMascot: we
  // remember the prior count and dispatch a reaction when it ticks up.
  // First-mount value is treated as the baseline so we don't fire on
  // initial state hydration.
  useReactionOnIncrease(inputs.successTaskCount, () => {
    dispatch({ type: 'EXTERNAL_REACT', kind: 'happy' })
  })
  useReactionOnIncrease(inputs.abortedTaskCount, () => {
    dispatch({ type: 'EXTERNAL_REACT', kind: 'frustrated' })
  })

  // ─── Sync: isWaiting → SET_WAITING event ────────────────────────────
  // Re-checks on every (input, phase) change so that if a reaction
  // briefly interrupts waitingJump, REACTION_DONE landing in 'resting'
  // immediately re-promotes back to waitingJump while isWaiting is still
  // true. The reducer's SET_WAITING transition is a no-op when the
  // requested phase already matches, so this is safe to fire repeatedly.
  useEffect(() => {
    if (inputs.isWaiting && state.phase !== 'waitingJump') {
      dispatch({ type: 'SET_WAITING', active: true, x: spot() })
    } else if (!inputs.isWaiting && state.phase === 'waitingJump') {
      dispatch({ type: 'SET_WAITING', active: false, x: 0 })
    }
  }, [inputs.isWaiting, state.phase, spot])

  // ─── Sync: isLeaving → SET_LEAVING event ────────────────────────────
  // Entering reads the body's on-screen X first, so the dive starts from
  // where the user sees it (even mid-hop). If the host calls the dive off,
  // the FSM drops back to resting; re-sending isActive then puts a mascot
  // that fell asleep meanwhile back to sleep (the reducer ignored that
  // SET_ACTIVE while leaving).
  useEffect(() => {
    if (inputs.isLeaving && state.phase !== 'leaving') {
      dispatch({ type: 'SET_LEAVING', active: true, currentVisualX: whereItIs() })
    } else if (!inputs.isLeaving && state.phase === 'leaving') {
      dispatch({ type: 'SET_LEAVING', active: false })
      dispatch({ type: 'SET_ACTIVE', active: inputs.isActive, x: spot() })
    }
  }, [inputs.isLeaving, inputs.isActive, state.phase, spot, whereItIs])

  // ─── Effect: idle-mode cycle timer ──────────────────────────────────
  // Self-rescheduling recursive timeout that fires CYCLE_IDLE_MODE on
  // the desired cadence for the *lifetime of the hook*.
  //
  // CRITICAL: this effect runs once on mount and is not redone on phase
  // changes. An earlier version had `[state.phase, state.idleMode]` as
  // deps, but the hop+rest cycle changes phase every 1.3–5.5s, which
  // tore down and rebuilt the 6–10s cycle timer faster than it could
  // ever fire — eye tracking effectively never triggered. Decoupling
  // from phase fixes that.
  //
  // It's safe to fire CYCLE_IDLE_MODE while the FSM is in non-idle
  // phases (beacon / reacting / inactive / waitingJump / leaving): the
  // reducer's guard short-circuits those into a no-op and the next tick
  // is already scheduled, so cycling resumes naturally once we're back
  // in idle.
  useEffect(() => {
    let timerId: number | null = null
    const schedule = () => {
      timerId = window.setTimeout(() => {
        timerId = null
        dispatch({ type: 'CYCLE_IDLE_MODE' })
        schedule()
      }, pickIdleCycleDelay())
    }
    schedule()
    return () => {
      if (timerId !== null) window.clearTimeout(timerId)
    }
  }, [])

  // ─── Effect: wander timer (resting → hopping / beacon) ───────────────
  // Fires WANDER_TICK after a delay. Warmup is used for the first
  // resting tick after waking/reaction; full random rest is used after
  // a beat ends (hop, beacon, or a beat passed in place) so the rhythm
  // matches the old hop+rest cycle (1300–5500ms total).
  //
  // Skipped entirely in track mode — that's the "stand still, eyes
  // follow cursor" idle behavior. The cycle timer above will eventually
  // flip idleMode back to 'wander' and re-arm this effect. Also skipped
  // when `still`: the body never moves, so no beat ever ends in a hop.
  useEffect(() => {
    const prevPhase = prevPhaseRef.current
    const beatPassed = state.beat !== prevBeatRef.current
    prevPhaseRef.current = state.phase
    prevBeatRef.current = state.beat

    if (state.phase !== 'resting') return
    if (state.idleMode === 'track') return
    if (inputs.still) return

    const beatEnded = prevPhase === 'hopping' || prevPhase === 'beacon' || beatPassed
    const delay = beatEnded ? pickPostHopRest() : WANDER_WARMUP_MS
    const id = window.setTimeout(() => {
      dispatch({ type: 'WANDER_TICK', ...driftRef.current })
    }, delay)
    return () => window.clearTimeout(id)
  }, [state.phase, state.idleMode, state.beat, inputs.still])

  // ─── Effect: beacon timer (beacon → resting) ────────────────────────
  // The beacon itself is pure CSS on the character (driven by the
  // `beacon` output); this only ends the episode.
  useEffect(() => {
    if (state.phase !== 'beacon') return
    const id = window.setTimeout(() => {
      dispatch({ type: 'BEACON_DONE' })
    }, BEACON_DURATION_MS)
    return () => window.clearTimeout(id)
  }, [state.phase])

  // ─── Effect: reaction timer (reacting → resting) ─────────────────────
  useEffect(() => {
    if (state.phase !== 'reacting') return
    const id = window.setTimeout(() => {
      dispatch({ type: 'REACTION_DONE' })
    }, HAPPY_DURATION_MS)
    return () => window.clearTimeout(id)
  }, [state.phase])

  // ─── Effect: the body ───────────────────────────────────────────────
  // Plays what the phase asks of it. Every motion starts where the body is
  // on the screen, whatever it was doing: the next animation takes over
  // first, and only then the one before is canceled, so nothing snaps back
  // to the un-animated style. `fill: forwards` holds the last frame.
  const motionRef = useRef<Animation | null>(null)
  const play = useCallback((keyframes: Keyframe[], options: KeyframeAnimationOptions, then?: () => void) => {
    const before = motionRef.current
    const motion = wanderRef.current!.animate(keyframes, { ...options, fill: 'forwards' })
    motionRef.current = motion
    before?.cancel()
    if (then) motion.onfinish = then
  }, [])
  /** Come to stand at `x`. */
  const land = useCallback((x: number, then?: () => void) => {
    const landing = buildLanding(window.getComputedStyle(wanderRef.current!).transform, x, !!latest.current.lifted)
    if (landing) play(landing.keyframes, landing.options, then)
    else {
      // It stands there, at the very start of a motion or without one.
      if (motionRef.current?.playState === 'running') play([{ transform: `translate(${x}px, 0) scale(1, 1)` }], { duration: 0 })
      then?.()
    }
  }, [play])

  const sleptRef = useRef(false)
  useLayoutEffect(() => {
    const slept = sleptRef.current
    sleptRef.current = state.phase === 'inactive'
    if (!wanderRef.current) return
    const x = state.position
    if (state.phase === 'hopping') {
      play(buildHopKeyframes(x, state.hopTarget), { duration: HOP_DURATION_MS, easing: 'ease-in-out' }, () => dispatch({ type: 'HOP_DONE' }))
    } else if (state.phase === 'leaving' && !latest.current.still) {
      // Crouch → spring up → drop out of sight.
      play(buildLeaveKeyframes(x), { duration: LEAVE_DURATION_MS - 20 })
    } else if (state.phase === 'waitingJump' && !latest.current.still) {
      // Jumps with a randomized rest between them, so it does not feel
      // mechanical. `over` stops every continuation of the loop.
      let over = false
      let rest: number | undefined
      const jump = () => {
        if (over) return
        play(buildJumpInPlaceKeyframes(1, x), { duration: JUMP_IN_PLACE_DURATION_MS, easing: 'ease-in-out' }, () => {
          if (!over) rest = window.setTimeout(jump, pickJumpRest())
        })
      }
      land(x, jump)
      return () => { over = true; window.clearTimeout(rest) }
    } else if (slept && latest.current.attends && !prefersReducedMotion()) {
      play(buildJumpInPlaceKeyframes(0.7, x), { duration: JUMP_IN_PLACE_DURATION_MS, easing: 'ease-in-out' })
    } else {
      land(x)
    }
  }, [state.phase, state.position, state.hopTarget, play, land])

  // ─── Click handler ──────────────────────────────────────────────────
  // Wakes it from sleep if needed (the agent snapshot's resetIdleTimer; the
  // SET_ACTIVE sync effect follows). CLICK also lifts the FSM into
  // 'reacting' from 'inactive', so the reaction starts immediately.
  const handleClick = useCallback(() => {
    if (state.phase === 'reacting' || state.phase === 'leaving') return
    if (inputs.isAsleep) inputs.onWakeFromSleep()
    dispatch({ type: 'CLICK', currentVisualX: whereItIs() })
  }, [state.phase, inputs, whereItIs])
  const goHome = useCallback(() => dispatch({ type: 'STAND', x: 0 }), [])
  const face = useCallback((facing: 'left' | 'right') => dispatch({ type: 'FACE', facing }), [])

  return {
    wanderRef,
    phase: state.phase,
    facing: state.facing,
    reaction: state.phase === 'reacting' ? state.reactionKind : null,
    beacon: state.phase === 'beacon',
    isEyeTracking: state.phase === 'resting' && state.idleMode === 'track',
    handleClick,
    position: state.position,
    goHome,
    face,
  }
}

/** Fire `onIncrease` exactly when `counter` ticks up. Mount-time value is
 *  treated as the baseline so initial hydration doesn't spuriously fire.
 *  Used to translate the agent snapshot's success/aborted task counters
 *  into one-shot EXTERNAL_REACT dispatches. */
function useReactionOnIncrease(counter: number | undefined, onIncrease: () => void): void {
  const value = counter ?? 0
  const prev = useRef(value)
  // We keep the callback in a ref so consumers can pass an inline arrow
  // without forcing the effect to re-run on every parent render.
  const cb = useRef(onIncrease)
  useEffect(() => { cb.current = onIncrease }, [onIncrease])

  useEffect(() => {
    if (value > prev.current) cb.current()
    prev.current = value
  }, [value])
}
