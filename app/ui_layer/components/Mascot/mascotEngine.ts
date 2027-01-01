// Pure behavior layer for the mascot — no React, no DOM access except for
// readCurrentTranslateX (which is a tiny inspection helper). All the
// timing, geometry, randomization, and state-transition logic that the
// React hooks need lives here, so the React side is just plumbing.
//
// The mascot's behavior is modeled as a finite state machine. A single
// `transition(state, event)` function describes every move; the React
// hook in useMascotBehavior is responsible for firing the events at the
// right time (timers, animation onfinish callbacks, click handlers) and
// applying the side effects each phase implies (start an animation, snap
// inline style, etc.).

// ─────────────────────────────────────────────────────────────────────
// Timing constants (milliseconds)
// ─────────────────────────────────────────────────────────────────────

/** How long one hop animation runs (crouch → arc → land → settle). */
export const HOP_DURATION_MS = 850

/** How long it takes to stand somewhere else on the ground (it falls asleep
 *  away from its center, say). */
export const SETTLE_DURATION_MS = 400

/** How long it takes to come down when a hop is cut short. */
export const LAND_DURATION_MS = 280

/** How long the body needs to come under the hand that picks it up. The
 *  desktop's window eases by the same curve (desktop/mascot/src/motion.rs). */
export const LIFT_DURATION_MS = 240
const LIFT_EASING = 'cubic-bezier(0.33, 1, 0.68, 1)'

/** Rest between hops, sampled uniformly in this range. Tuned so the
 *  cumulative cycle (hop + rest) matches the original 1300–5500ms feel:
 *  hop is 850ms, so a 450–4650ms rest keeps total cycle 1300–5500ms. */
export const POST_HOP_REST_MIN_MS = 450
export const POST_HOP_REST_MAX_MS = 4650

/** Short delay between "mascot becomes active again" (waking from sleep,
 *  reaction ending) and the first new hop. Keeps the mascot from feeling
 *  sluggish on transitions but doesn't fire instantly. */
export const WANDER_WARMUP_MS = 300

/** How long the happy reaction holds — the body stays still at the
 *  click position, > < eyes show, rays burst (rays have their own
 *  shorter CSS animation, ~420ms). */
export const HAPPY_DURATION_MS = 700

/** A single vertical jump-in-place takes this long. Matched to the hop
 *  duration so the squash-and-stretch beats land on the same rhythm —
 *  the in-place jump should read as "same character, just vertical". */
export const JUMP_IN_PLACE_DURATION_MS = HOP_DURATION_MS

/** Rest between consecutive in-place jumps, sampled uniformly in this
 *  range. Shorter than the wander rest because the agent is "expectant"
 *  — repeated little hops feel more attentive than long pauses. */
export const JUMP_REST_MIN_MS = 250
export const JUMP_REST_MAX_MS = 500

/** Idle-mode cycle interval. The mascot switches between wandering
 *  (hopping around the stage) and tracking (standing still with eyes
 *  following the cursor) on this rhythm — randomized so it doesn't
 *  feel mechanical. */
export const IDLE_CYCLE_MIN_MS = 6_000
export const IDLE_CYCLE_MAX_MS = 10_000

/** Beacon episode length. Must cover the 4 antenna pulses (.beaconPulsing in
 *  Mascot.module.css). */
export const BEACON_DURATION_MS = 4000

/** Odds that a rest beat plays a beacon instead of a hop. Kept low so
 *  wandering and idling dominate and the beacon stays a rare treat. */
export const BEACON_CHANCE = 0.06

/** Exit dive length (crouch, spring up, drop out of sight). The host keeps
 *  the mascot mounted this long after asking it to leave. */
export const LEAVE_DURATION_MS = 1000

/** How far the exit dive drops: enough to fully disappear behind the New
 *  Chat input shell for any mascot size that surface uses. */
export const LEAVE_DROP_PX = 90

// ─────────────────────────────────────────────────────────────────────
// Geometry constants
// ─────────────────────────────────────────────────────────────────────

/** Per-hop step size limits. Caps the maximum DISTANCE of a single hop so
 *  the mascot never looks like it's teleporting — only the cumulative
 *  path covers the stage's full range. */
export const MIN_HOP_STEP_PX = 20
export const MAX_HOP_STEP_PX = 80

// ─────────────────────────────────────────────────────────────────────
// DOM-inspection helpers
// ─────────────────────────────────────────────────────────────────────

/** Where the body is now, also in the middle of a hop: how far its middle is
 *  from where it started. (Squash and stretch are around its middle.) */
export function readCurrentTranslateX(el: HTMLElement): number {
  const { transform } = window.getComputedStyle(el)
  return transform === 'none' ? 0 : new DOMMatrix(transform).e
}

/** The system asks for less motion. */
export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

// ─────────────────────────────────────────────────────────────────────
// Geometry helpers
// ─────────────────────────────────────────────────────────────────────

/** Maximum amount the mascot's center can drift left/right of the stage
 *  midpoint before its edge crosses the stage's content area. */
export function computeMaxAmplitude(stageContentWidth: number, effectiveSize: number): number {
  return Math.max(0, (stageContentWidth - effectiveSize) / 2)
}

/** Pick a uniform-random rest delay in [POST_HOP_REST_MIN_MS, POST_HOP_REST_MAX_MS]. */
export function pickPostHopRest(): number {
  return POST_HOP_REST_MIN_MS + Math.random() * (POST_HOP_REST_MAX_MS - POST_HOP_REST_MIN_MS)
}

/** Pick the next random hop target. Constrains the step DISTANCE (not
 *  position), so each hop is a believable little leap regardless of
 *  panel width. Retries with random direction so the mascot naturally
 *  drifts away from the stage edges without explicit edge logic. */
export function pickRandomHopTarget(prev: number, maxAmp: number): number {
  if (maxAmp <= 0) return 0

  const minStep = Math.min(MIN_HOP_STEP_PX, maxAmp)
  const maxStep = Math.min(MAX_HOP_STEP_PX, maxAmp * 2)
  if (maxStep <= minStep) {
    // Stage is too tight to randomize meaningfully — just bounce to the
    // other side of the current position, clamped to range.
    return -Math.sign(prev || 1) * Math.min(maxAmp, minStep)
  }

  for (let i = 0; i < 8; i++) {
    const step = minStep + Math.random() * (maxStep - minStep)
    const dir = Math.random() < 0.5 ? -1 : 1
    const candidate = prev + step * dir
    if (candidate >= -maxAmp && candidate <= maxAmp) return candidate
  }
  // After repeated misses (near an edge), force a step toward the center.
  return prev > 0
    ? Math.max(-maxAmp, prev - maxStep)
    : Math.min(maxAmp, prev + maxStep)
}

// ─────────────────────────────────────────────────────────────────────
// Animation keyframe builders
// ─────────────────────────────────────────────────────────────────────

/** Build the WAAPI keyframe sequence for a hop. Eight keyframes:
 *  rest → crouch → push off → peak → descent → land (heavy squash) →
 *  recover → settle. Arc height scales with hop distance so short hops
 *  have low arcs and tall hops have proper-looking ones. */
export function buildHopKeyframes(start: number, target: number): Keyframe[] {
  const distance = target - start
  const mid = start + distance / 2
  const arcH = Math.min(22, Math.max(8, Math.abs(distance) * 0.28))
  const arcMid = arcH * 0.65

  return [
    { transform: `translate(${start}px, 0) scale(1, 1)`, offset: 0 },
    // Crouch — wider + shorter, slight dip into the floor.
    { transform: `translate(${start}px, 4px) scale(1.15, 0.85)`, offset: 0.18 },
    // Push off — body stretches up as it leaves the ground.
    { transform: `translate(${start + distance * 0.25}px, -${arcMid}px) scale(0.92, 1.10)`, offset: 0.35 },
    // Peak — apex of the arc.
    { transform: `translate(${mid}px, -${arcH}px) scale(0.94, 1.06)`, offset: 0.5 },
    // Descent — still stretched, approaching landing spot.
    { transform: `translate(${start + distance * 0.75}px, -${arcMid}px) scale(0.95, 1.06)`, offset: 0.65 },
    // Landing — heaviest squash, absorbs the impact.
    { transform: `translate(${target}px, 4px) scale(1.18, 0.82)`, offset: 0.80 },
    // Recovery — half-squash on the way back to neutral.
    { transform: `translate(${target}px, 2px) scale(1.05, 0.96)`, offset: 0.90 },
    // Settle — back to rest at the new spot.
    { transform: `translate(${target}px, 0) scale(1, 1)`, offset: 1 },
  ]
}

/** From however the body is on the screen now to standing at `x`: null when
 *  it does so already. `from` is its computed transform, so a motion cut
 *  short goes on from where the user sees it. In the air it comes down on its
 *  feet and gives a little; `lifted` (a hand has it) it does not touch the
 *  ground. */
export function buildLanding(from: string, x: number, lifted: boolean): { keyframes: Keyframe[]; options: KeyframeAnimationOptions } | null {
  const now = new DOMMatrix(from === 'none' ? undefined : from)
  if (Math.abs(now.e - x) < 0.5 && Math.abs(now.f) < 0.5 && Math.abs(now.a - 1) < 0.01 && Math.abs(now.d - 1) < 0.01) return null
  const start: Keyframe = { transform: now.toString() }
  const stands: Keyframe = { transform: `translate(${x}px, 0) scale(1, 1)` }
  if (lifted) return { keyframes: [start, stands], options: { duration: LIFT_DURATION_MS, easing: LIFT_EASING } }
  if (now.f > -2) return { keyframes: [start, stands], options: { duration: Math.abs(now.e - x) < 2 ? LAND_DURATION_MS : SETTLE_DURATION_MS, easing: 'ease-in-out' } }
  return {
    keyframes: [
      { ...start, easing: 'cubic-bezier(0.5, 0, 0.9, 0.6)' },
      { transform: `translate(${x}px, 3px) scale(1.1, 0.9)`, offset: 0.45, easing: 'cubic-bezier(0.3, 0, 0.3, 1)' },
      { transform: `translate(${x}px, 0) scale(0.985, 1.02)`, offset: 0.78, easing: 'ease-in-out' },
      stands,
    ],
    options: { duration: LAND_DURATION_MS },
  }
}

/** Vertical jump-in-place keyframes. Mirrors buildHopKeyframes' full
 *  eight-beat structure (rest → crouch → push off → peak → descent →
 *  land → recover → settle) with translateX locked throughout, so
 *  the animation reads as the same character motion as a hop — just
 *  vertical. Skipping the push-off / descent / recovery beats (as an
 *  earlier 5-keyframe version did) makes the jump feel stiff and
 *  un-Pixar; keeping them all preserves the squash-and-stretch arc.
 *  `scale`: how far it moves, for a mascot smaller than usual. `x`: where it
 *  stands. */
export function buildJumpInPlaceKeyframes(scale = 1, x = 0): Keyframe[] {
  const arcH = 18 * scale
  const arcMid = arcH * 0.65
  const dip = 4 * scale

  return [
    // Rest.
    { transform: `translate(${x}px, 0) scale(1, 1)`, offset: 0 },
    // Crouch — wider + shorter, slight dip into the floor.
    { transform: `translate(${x}px, ${dip}px) scale(1.15, 0.85)`, offset: 0.18 },
    // Push off — body stretches up as feet leave the ground.
    { transform: `translate(${x}px, ${-arcMid}px) scale(0.92, 1.10)`, offset: 0.35 },
    // Peak — apex of the arc.
    { transform: `translate(${x}px, ${-arcH}px) scale(0.94, 1.06)`, offset: 0.5 },
    // Descent — still stretched on the way back down.
    { transform: `translate(${x}px, ${-arcMid}px) scale(0.95, 1.06)`, offset: 0.65 },
    // Landing — heaviest squash, absorbs the impact.
    { transform: `translate(${x}px, ${dip}px) scale(1.18, 0.82)`, offset: 0.80 },
    // Recovery — half-squash on the way back to neutral.
    { transform: `translate(${x}px, ${dip / 2}px) scale(1.05, 0.96)`, offset: 0.90 },
    // Settle.
    { transform: `translate(${x}px, 0) scale(1, 1)`, offset: 1 },
  ]
}

/** Exit dive keyframes, starting from wherever the body stands (`x`).
 *  Per-SEGMENT easing (each keyframe's `easing` shapes the leg that leaves
 *  it): one global curve over a multi-beat sequence averages out to near-
 *  linear motion, and the crouch, launch and fall each need their own
 *  physics. */
export function buildLeaveKeyframes(x: number): Keyframe[] {
  return [
    // Settle into the crouch: decelerating sink.
    { transform: `translate(${x}px, 0) scale(1, 1)`, offset: 0, easing: 'ease-in-out' },
    // Launch: explosive push-off that decelerates into the apex.
    { transform: `translate(${x}px, 4px) scale(1.18, 0.82)`, offset: 0.35, easing: 'cubic-bezier(0.2, 0.9, 0.35, 1)' },
    // Hang: near-still float at the top of the arc.
    { transform: `translate(${x}px, -28px) scale(0.9, 1.12)`, offset: 0.6, easing: 'linear' },
    // Gravity: accelerating dive out of sight.
    { transform: `translate(${x}px, -26px) scale(0.94, 1.06)`, offset: 0.68, easing: 'cubic-bezier(0.55, 0, 0.85, 0.36)' },
    { transform: `translate(${x}px, ${LEAVE_DROP_PX}px) scale(0.95, 1.02)`, offset: 1 },
  ]
}

/** Sample a uniform-random rest delay in [JUMP_REST_MIN_MS, JUMP_REST_MAX_MS]. */
export function pickJumpRest(): number {
  return JUMP_REST_MIN_MS + Math.random() * (JUMP_REST_MAX_MS - JUMP_REST_MIN_MS)
}

/** Sample a uniform-random idle-mode cycle interval. */
export function pickIdleCycleDelay(): number {
  return IDLE_CYCLE_MIN_MS + Math.random() * (IDLE_CYCLE_MAX_MS - IDLE_CYCLE_MIN_MS)
}

// ─────────────────────────────────────────────────────────────────────
// State machine
// ─────────────────────────────────────────────────────────────────────

/** What the mascot is currently doing.
 *
 *  - `inactive`: not wandering because the mascot is asleep. It sits at
 *    its place, body not animated.
 *  - `resting`: awake, between hops. Breathing animation only. The
 *    wander timer is counting down toward the next rest beat (wander mode
 *    only; track mode just sits and lets the eyes follow cursor).
 *  - `hopping`: a hop animation is in flight.
 *  - `beacon`: a rest beat spent standing while the antenna
 *    pulses. Replaces a hop on BEACON_CHANCE of beats; never overlaps a
 *    hop or a reaction.
 *  - `reacting`: a click or external trigger pinned the body for a
 *    reaction (happy on click / task success; frustrated on task abort).
 *  - `waitingJump`: agent is waiting for a user reply, or the host shows it
 *    at work. The body is pinned and loops vertical jumps in place.
 *  - `leaving`: the exit dive is playing. Final: every event except
 *    SET_LEAVING is ignored.
 */
export type Phase =
  | 'inactive'
  | 'resting'
  | 'hopping'
  | 'beacon'
  | 'reacting'
  | 'waitingJump'
  | 'leaving'

/** Which reaction visual to render while phase === 'reacting'.
 *  - `happy`: > < eyes + yellow ray burst (click + task success).
 *  - `frustrated`: flat eye dashes (task aborted/error). */
export type ReactionKind = 'happy' | 'frustrated'

/** Cycles within the `resting` phase to keep idle behavior varied.
 *  - `wander`: existing behavior — pick a random hop target periodically.
 *  - `track`:  stand still and let the eyes follow the cursor.
 *  Cycled on a randomized timer in useMascotBehavior. */
export type IdleMode = 'wander' | 'track'

export interface EngineState {
  phase: Phase
  /** Where the mascot's rest position is, in px translateX from center. */
  position: number
  /** Where the current hop is heading (only meaningful in 'hopping'). */
  hopTarget: number
  /** Visual orientation — set on hop start to match direction of travel. */
  facing: 'left' | 'right'
  /** Which reaction is being played. Only meaningful while phase === 'reacting'. */
  reactionKind: ReactionKind
  /** Current idle behavior. Determines whether 'resting' arms the wander
   *  timer or stays put for eye-tracking. */
  idleMode: IdleMode
  /** Counts rest beats that passed in place (no room to hop). Each bump
   *  re-arms the wander timer, so a mascot that cannot move still keeps
   *  the regular beat rhythm (and its beacon odds). */
  beat: number
}

export const INITIAL_STATE: EngineState = {
  phase: 'inactive',
  position: 0,
  hopTarget: 0,
  facing: 'right',
  reactionKind: 'happy',
  idleMode: 'wander',
  beat: 0,
}

export type EngineEvent =
  /** External world says "wander is/isn't allowed right now" (driven by
   *  whether the mascot is asleep). `x`: where it then sleeps. */
  | { type: 'SET_ACTIVE', active: boolean, x: number }
  /** Wander timer expired; end the rest beat with a beacon or a hop. */
  | { type: 'WANDER_TICK', maxAmp: number, middle: number }
  /** The hop's WAAPI animation reached offset 1. */
  | { type: 'HOP_DONE' }
  /** The beacon timer expired. */
  | { type: 'BEACON_DONE' }
  /** The reaction timer expired. */
  | { type: 'REACTION_DONE' }
  /** User clicked the mascot. Carries the visual X at click time so
   *  the reacting phase can pin the body to the right spot. */
  | { type: 'CLICK', currentVisualX: number }
  /** External trigger (task end success/aborted) — pins the body at the
   *  current rest position and plays the requested reaction kind. */
  | { type: 'EXTERNAL_REACT', kind: ReactionKind }
  /** Cycle timer fired — flip between wander and track idle modes.
   *  Only meaningful in the active idle phases (resting/hopping); other
   *  phases ignore it. */
  | { type: 'CYCLE_IDLE_MODE' }
  /** External signal that the agent has entered (active=true) or exited
   *  (active=false) the waiting-for-user-reply state. `x`: where it jumps. */
  | { type: 'SET_WAITING', active: boolean, x: number }
  /** The host has it stand still at `x`, also in the middle of a hop. */
  | { type: 'STAND', x: number }
  /** It looked that way last, and goes on facing it. */
  | { type: 'FACE', facing: 'left' | 'right' }
  /** The host started (active=true) or called off (active=false) the exit
   *  dive. `currentVisualX` pins the dive to where the body is on screen. */
  | { type: 'SET_LEAVING', active: boolean, currentVisualX?: number }

export function transition(state: EngineState, event: EngineEvent): EngineState {
  // The exit dive is final: only the host calling it off gets through.
  if (state.phase === 'leaving' && event.type !== 'SET_LEAVING') return state

  switch (event.type) {
    case 'SET_ACTIVE': {
      if (event.active) {
        // Become active. If we were stuck inactive, drop into resting
        // and let the wander loop start. Active phases pass through.
        return state.phase === 'inactive'
          ? { ...state, phase: 'resting' }
          : state
      }
      // Become inactive — cancel any current activity. The React side
      // animates the body to where it sleeps.
      return { ...state, phase: 'inactive', position: event.x, hopTarget: event.x }
    }

    case 'WANDER_TICK': {
      // Only the resting phase honors wander ticks. The wander effect
      // already clears its timer on phase change, but the reducer guard
      // protects against any leftover dispatch from a race.
      if (state.phase !== 'resting') return state
      // Once in a while, spend this rest beat on a beacon instead of a hop.
      if (Math.random() < BEACON_CHANCE) return { ...state, phase: 'beacon' }
      const target = event.middle + pickRandomHopTarget(state.position - event.middle, event.maxAmp)
      // No room to move (a stationary mascot, or a stage too tight for a
      // visible hop): the beat passes in place. A sub-pixel hop would only
      // flip facing, so skip it, and bump `beat` to re-arm the timer.
      if (Math.abs(target - state.position) < 1) return { ...state, beat: state.beat + 1 }
      return {
        ...state,
        phase: 'hopping',
        hopTarget: target,
        facing: target > state.position ? 'right' : 'left',
      }
    }

    case 'HOP_DONE': {
      if (state.phase !== 'hopping') return state
      // Hop reached its target — that's now the resting position.
      return { ...state, phase: 'resting', position: state.hopTarget }
    }

    case 'BEACON_DONE': {
      if (state.phase !== 'beacon') return state
      return { ...state, phase: 'resting' }
    }

    case 'REACTION_DONE': {
      if (state.phase !== 'reacting') return state
      return { ...state, phase: 'resting' }
    }

    case 'CLICK': {
      // Already reacting? Ignore — don't restart mid-reaction.
      if (state.phase === 'reacting') return state
      // From any other phase (including 'inactive' for the wake-from-
      // sleep path, and 'beacon', which the click cuts short so happy
      // never pairs with a beacon), snap to the click X and react.
      return {
        ...state,
        phase: 'reacting',
        position: event.currentVisualX,
        hopTarget: event.currentVisualX,
        reactionKind: 'happy',
      }
    }

    case 'EXTERNAL_REACT': {
      // Already reacting? Ignore — don't stack/override an in-flight
      // reaction. Otherwise pin where the body stands, or where the hop it
      // is in ends, and play the requested kind.
      if (state.phase === 'reacting') return state
      const x = state.phase === 'hopping' ? state.hopTarget : state.position
      return { ...state, phase: 'reacting', position: x, hopTarget: x, reactionKind: event.kind }
    }

    case 'CYCLE_IDLE_MODE': {
      // Only flips during the active idle phases. Reacting/inactive/
      // waitingJump explicitly ignore — those phases own their own
      // visuals and would look wrong if the eyes started tracking
      // mid-reaction or mid-jump. The cycle effect re-arms when phase
      // returns to resting, so a tick missed during e.g. a hop comes
      // back on the next cycle.
      if (state.phase !== 'resting' && state.phase !== 'hopping') return state
      return { ...state, idleMode: state.idleMode === 'wander' ? 'track' : 'wander' }
    }

    case 'SET_WAITING': {
      if (event.active) {
        // Enter waiting jump from anywhere except 'reacting' (don't
        // interrupt an in-flight reaction — REACTION_DONE will land us
        // back in 'resting' and the React-side re-sync effect will
        // promote into waitingJump on the next render).
        if (state.phase === 'reacting') return state
        return { ...state, phase: 'waitingJump', position: event.x, hopTarget: event.x }
      }
      // Leaving waiting — drop back into the normal idle loop. The
      // wander/track cycle picks up wherever idleMode left off.
      if (state.phase !== 'waitingJump') return state
      return { ...state, phase: 'resting' }
    }

    case 'STAND': {
      const moves = state.phase === 'hopping' || state.phase === 'waitingJump'
      return { ...state, phase: moves ? 'resting' : state.phase, position: event.x, hopTarget: event.x }
    }

    case 'FACE':
      return state.facing === event.facing ? state : { ...state, facing: event.facing }

    case 'SET_LEAVING': {
      if (event.active) {
        if (state.phase === 'leaving') return state
        // Interrupts anything, reactions included: the host is about to
        // unmount the mascot, so the dive must start now.
        const x = event.currentVisualX ?? state.position
        return { ...state, phase: 'leaving', position: x, hopTarget: x }
      }
      // Called off before the host unmounted us: back to the idle loop.
      if (state.phase !== 'leaving') return state
      return { ...state, phase: 'resting' }
    }
  }
}
