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

/** How long the "settle back to center" animation runs when the mascot
 *  stops wandering (it falls asleep, or a waiting jump starts mid-hop). */
export const SETTLE_DURATION_MS = 400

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

/** Beacon episode length (stand-taller ramp + 4 antenna pulses + return).
 *  Must cover the CSS `mascotBeaconStand` duration in Mascot.module.css. */
export const BEACON_DURATION_MS = 4800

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

/** Matches var(--space-3) in Mascot.module.css — used to compute the
 *  mascot's available wander range from the stage's outer width. */
export const STAGE_EDGE_PADDING_PX = 12

/** Per-hop step size limits. Caps the maximum DISTANCE of a single hop so
 *  the mascot never looks like it's teleporting — only the cumulative
 *  path covers the stage's full range. */
export const MIN_HOP_STEP_PX = 20
export const MAX_HOP_STEP_PX = 80

/** The mascot's size as a fraction of the stage's content HEIGHT.
 *
 *  Height, not width, because that's what the scene is anchored to:
 *  .bgDay/.bgNight are sized `height: var(--bg-zoom) * 100%` and the grass
 *  line lands at a fixed percentage of stage height, so the mascot has to
 *  track the same dimension to keep its scale relative to the scene fixed.
 *  Before this existed the size was a hard 80px, so resizing the widget grew
 *  the world around a mascot that stayed put — the resize bug.
 *
 *  0.18 is back-solved from the old constant at the default widget size, so a
 *  default-size Mascot widget still renders at roughly 80px. Retune by eye. */
export const MASCOT_SIZE_RATIO = 0.18
export const MASCOT_SIZE_MIN_PX = 44
export const MASCOT_SIZE_MAX_PX = 200

/** The mascot's rendered size for a given stage height. */
export function computeMascotSize(stageContentHeight: number): number {
  const scaled = stageContentHeight * MASCOT_SIZE_RATIO
  return Math.round(Math.min(Math.max(scaled, MASCOT_SIZE_MIN_PX), MASCOT_SIZE_MAX_PX))
}

/** The background scene image's aspect ratio (3168x1344; day and night
 *  files must share this shape). */
export const BG_IMAGE_ASPECT = 3168 / 1344

/** Baseline scale of the scene: the image renders BG_SCENE_ZOOM x stage
 *  height tall. MUST match --bg-zoom in Mascot.module.css. */
export const BG_SCENE_ZOOM = 4

/** The smallest wheel-zoom at which the scene still covers the stage
 *  horizontally, so zooming out can never expose empty stage around the
 *  scene. The image is sized height-only (BG_SCENE_ZOOM x stage height,
 *  width from aspect) and scaled by the user zoom, so its on-screen width
 *  is aspect x BG_SCENE_ZOOM x stageHeight x zoom — solve that >= stage
 *  width for zoom. Wide, short stages (a 3x1-card widget) push this floor
 *  above the static minimum; square-ish stages leave it below, where the
 *  static minimum still applies. Vertical coverage needs no equivalent:
 *  its worst-case floors (~0.27 top, ~0.19 bottom, from the grass-line
 *  anchoring math in Mascot.module.css) sit below the static minimum.
 *
 *  Callers pass the stage's CLIENT box (content + padding), because the
 *  scene container is inset: 0 over the whole padded stage. */
export function computeMinCoverZoom(stageClientWidth: number, stageClientHeight: number): number {
  if (stageClientWidth <= 0 || stageClientHeight <= 0) return 0
  return stageClientWidth / (BG_IMAGE_ASPECT * BG_SCENE_ZOOM * stageClientHeight)
}

// ─────────────────────────────────────────────────────────────────────
// DOM-inspection helpers
// ─────────────────────────────────────────────────────────────────────

/** Reads the wander element's current *visual* X position — meaning the
 *  point on screen where the element's origin is right now.
 *
 *  This is more than just reading the matrix's translateX. The hop
 *  keyframes use `translate(...) scale(...)`, and the element has
 *  `transform-origin: 50% 95%` (anchored near the feet). A scale around
 *  a non-(0,0) origin visually shifts the element by
 *  `origin_x * (1 - scale_x)`. So a mid-hop matrix like
 *  `matrix(0.94, 0, 0, 1.06, 20, -18)` (peak of the arc) has tx=20 but
 *  the body is actually drawn at `20 + 60*(1-0.94) = 23.6px` in viewport
 *  X. Reading just `tx` and snapping the inline style to `translate(20,
 *  …)` would teleport the body by ~3.6px sideways. We need the effective
 *  visual position so the click handler can pin the body exactly where
 *  the user saw it.
 */
export function readCurrentTranslateX(el: HTMLElement): number {
  const style = window.getComputedStyle(el)
  const t = style.transform
  if (!t || t === 'none') return 0

  let scaleX = 1
  let translateX = 0

  const m2 = t.match(/matrix\(([^)]+)\)/)
  if (m2) {
    const v = m2[1].split(',').map(s => parseFloat(s.trim()))
    if (Number.isFinite(v[0])) scaleX = v[0]
    if (Number.isFinite(v[4])) translateX = v[4]
  } else {
    const m3 = t.match(/matrix3d\(([^)]+)\)/)
    if (m3) {
      const v = m3[1].split(',').map(s => parseFloat(s.trim()))
      if (Number.isFinite(v[0])) scaleX = v[0]
      if (Number.isFinite(v[12])) translateX = v[12]
    }
  }

  // transformOrigin's computed value is already resolved to pixels
  // ("60px 114px" for 50% 95% on a 120px-wide element).
  const ox = parseFloat(style.transformOrigin.split(/\s+/)[0] ?? '0') || 0

  return translateX + ox * (1 - scaleX)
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

/** Two-keyframe ease used for non-hop transitions (mascot being pinned
 *  to the center, or recovering from a mid-hop interruption). */
export function buildSettleKeyframes(start: number, target: number): Keyframe[] {
  return [
    { transform: `translate(${start}px, 0) scale(1, 1)` },
    { transform: `translate(${target}px, 0) scale(1, 1)` },
  ]
}

/** Vertical jump-in-place keyframes. Mirrors buildHopKeyframes' full
 *  eight-beat structure (rest → crouch → push off → peak → descent →
 *  land → recover → settle) with translateX locked to 0 throughout, so
 *  the animation reads as the same character motion as a hop — just
 *  vertical. Skipping the push-off / descent / recovery beats (as an
 *  earlier 5-keyframe version did) makes the jump feel stiff and
 *  un-Pixar; keeping them all preserves the squash-and-stretch arc. */
export function buildJumpInPlaceKeyframes(): Keyframe[] {
  const arcH = 18
  const arcMid = arcH * 0.65

  return [
    // Rest.
    { transform: 'translate(0px, 0) scale(1, 1)', offset: 0 },
    // Crouch — wider + shorter, slight dip into the floor.
    { transform: 'translate(0px, 4px) scale(1.15, 0.85)', offset: 0.18 },
    // Push off — body stretches up as feet leave the ground.
    { transform: `translate(0px, ${-arcMid}px) scale(0.92, 1.10)`, offset: 0.35 },
    // Peak — apex of the arc.
    { transform: `translate(0px, ${-arcH}px) scale(0.94, 1.06)`, offset: 0.5 },
    // Descent — still stretched on the way back down.
    { transform: `translate(0px, ${-arcMid}px) scale(0.95, 1.06)`, offset: 0.65 },
    // Landing — heaviest squash, absorbs the impact.
    { transform: 'translate(0px, 4px) scale(1.18, 0.82)', offset: 0.80 },
    // Recovery — half-squash on the way back to neutral.
    { transform: 'translate(0px, 2px) scale(1.05, 0.96)', offset: 0.90 },
    // Settle.
    { transform: 'translate(0px, 0) scale(1, 1)', offset: 1 },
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
 *    center, body not animated.
 *  - `resting`: awake, between hops. Breathing animation only. The
 *    wander timer is counting down toward the next rest beat (wander mode
 *    only; track mode just sits and lets the eyes follow cursor).
 *  - `hopping`: a hop animation is in flight.
 *  - `beacon`: a rest beat spent standing taller while the antenna
 *    pulses. Replaces a hop on BEACON_CHANCE of beats; never overlaps a
 *    hop or a reaction.
 *  - `reacting`: a click or external trigger pinned the body for a
 *    reaction (happy on click / task success; frustrated on task abort).
 *  - `waitingJump`: agent is waiting for a user reply. The body is pinned
 *    at the stage center and loops vertical jumps in place.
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
 *  - `frustrated`: flat eye dashes + sweat drop (task aborted/error). */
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
   *  whether the mascot is asleep). */
  | { type: 'SET_ACTIVE', active: boolean }
  /** Wander timer expired; end the rest beat with a beacon or a hop. */
  | { type: 'WANDER_TICK', maxAmp: number }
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
   *  (active=false) the waiting-for-user-reply state. */
  | { type: 'SET_WAITING', active: boolean }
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
      // Become inactive — cancel any current activity and reset position.
      // The React side animates the body back to center.
      return { ...state, phase: 'inactive', position: 0, hopTarget: 0 }
    }

    case 'WANDER_TICK': {
      // Only the resting phase honors wander ticks. The wander effect
      // already clears its timer on phase change, but the reducer guard
      // protects against any leftover dispatch from a race.
      if (state.phase !== 'resting') return state
      // Once in a while, spend this rest beat on a beacon instead of a hop.
      if (Math.random() < BEACON_CHANCE) return { ...state, phase: 'beacon' }
      const target = pickRandomHopTarget(state.position, event.maxAmp)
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
      // reaction. Otherwise pin at the current rest position (no hop
      // interruption snap because external reactions usually arrive
      // outside of motion) and play the requested kind.
      if (state.phase === 'reacting') return state
      return {
        ...state,
        phase: 'reacting',
        hopTarget: state.position,
        reactionKind: event.kind,
      }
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
        // promote into waitingJump on the next render). Snap position
        // to 0 because the jump animation runs in-place at the stage
        // center.
        if (state.phase === 'reacting') return state
        return { ...state, phase: 'waitingJump', position: 0, hopTarget: 0 }
      }
      // Leaving waiting — drop back into the normal idle loop. The
      // wander/track cycle picks up wherever idleMode left off.
      if (state.phase !== 'waitingJump') return state
      return { ...state, phase: 'resting' }
    }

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
