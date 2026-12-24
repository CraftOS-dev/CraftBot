import { useEffect, useRef, useState, type CSSProperties, type Ref } from 'react'
import { LEFT_EYE_D, RIGHT_EYE_D, CHEST_D, FOREHEAD_D, ANTENNA_D } from './mascotPaths'
import { getPose } from './poses'
import type { MascotState } from './types'
import type { ReactionKind } from './mascotEngine'
import styles from './Mascot.module.css'

interface Props {
  state: MascotState
  size?: number
  /** Incremented externally to trigger a celebratory wiggle (at most one
   *  per WIGGLE_COOLDOWN_MS). */
  completedCount?: number
  /** Visual orientation. 'right' is the default (matches the original art);
   *  'left' has the eyes on the left and the antenna on the right side of the
   *  chest. The chest itself is the same in both directions. */
  facing?: 'left' | 'right'
  /** When non-null, renders one of the reaction visuals (body still stays
   *  pinned by the FSM). 'happy' = > < eyes + yellow ray burst; 'frustrated'
   *  = flat eye dashes. null = normal eye paths. */
  reaction?: ReactionKind | null
  /** External handle to the <g> that wraps the eyes. useCursorEyeTracking
   *  writes its `transform` attribute directly for the idle eye-following
   *  animation; the component must NOT bind that attribute in JSX or React
   *  will clobber the hook's writes on every render. The hook also sets
   *  --mascot-antenna-x on this <svg>, which slides the antenna parts
   *  (.antennaPart) sideways, opposite the gaze. */
  eyeGroupRef?: Ref<SVGGElement>
  /** Beacon episode: when true, the antenna emits a yellow light wave (4
   *  pulses); the body does not move. Driven externally (the engine's
   *  'beacon' phase) so it never overlaps other behaviors. */
  beacon?: boolean
  /** false: a still picture of the mascot (older messages, the sidebar, the
   *  settings). Default true. */
  animated?: boolean
  /** It stands still and only blinks now and then. For a mascot that is on
   *  the screen all day: its endless animations keep the graphics chip
   *  drawing 60 times a second. */
  rests?: boolean
}

// ─────────────────────────────────────────────────────────────────────
// Geometry & visual constants
// ─────────────────────────────────────────────────────────────────────

// The white square spans x = 9 to 157, its middle is 83. The head turns
// around that middle: the eyes (their middle is 101.5) slide to one side of
// it and the antenna (48.3), which stands behind it, to the other. See
// .eyeTurn and .antennaTurn.

// Happy-reaction "> <" bracket eyes. Positioned slightly below the default
// eye Y so the brackets sit at "smiling-cheek" height, not "eyebrow" height.
const HAPPY_EYE_Y = 115
const HAPPY_EYE_HALF_SIZE = 8
const HAPPY_EYE_LEFT_X = 82
const HAPPY_EYE_RIGHT_X = 123.25

// Frustrated-reaction "— —" flat eye dashes. At the regular eye Y so the
// expression reads as flat-stare-into-the-void rather than smiling.
const FLAT_EYE_Y = 100
const FLAT_EYE_HALF_WIDTH = 7

// 12 rays at 30° intervals — even starburst around the body center.
const HAPPY_RAY_COUNT = 12

// ─────────────────────────────────────────────────────────────────────
// Sub-renderers — one per face variant + overlay
// ─────────────────────────────────────────────────────────────────────

/** The "normal" eye paths: two filled SVG shapes from mascotPaths, classed
 *  with .eye (blinking) or .eyeClosed (sleeping) based on pose. */
function RestingEyes({ closed }: { closed: boolean }) {
  const eyeClass = closed ? styles.eyeClosed : styles.eye
  return (
    <>
      <g className={`${eyeClass} ${styles.eyeLeft}`}>
        <path d={LEFT_EYE_D} className={styles.eyeFill} transform="translate(82,93)" />
      </g>
      <g className={`${eyeClass} ${styles.eyeRight}`}>
        <path d={RIGHT_EYE_D} className={styles.eyeFill} transform="translate(123.25,92.75)" />
      </g>
    </>
  )
}

/** Happy "> <" bracket eyes. Polylines because the original eye paths are
 *  solid fills and don't deform into brackets cleanly. Both eyes use the
 *  same color for visual unity during the reaction. */
function HappyEyes() {
  const leftPoints =
    `${HAPPY_EYE_LEFT_X - HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y - HAPPY_EYE_HALF_SIZE} ` +
    `${HAPPY_EYE_LEFT_X + HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y} ` +
    `${HAPPY_EYE_LEFT_X - HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y + HAPPY_EYE_HALF_SIZE}`
  const rightPoints =
    `${HAPPY_EYE_RIGHT_X + HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y - HAPPY_EYE_HALF_SIZE} ` +
    `${HAPPY_EYE_RIGHT_X - HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y} ` +
    `${HAPPY_EYE_RIGHT_X + HAPPY_EYE_HALF_SIZE},${HAPPY_EYE_Y + HAPPY_EYE_HALF_SIZE}`
  return (
    <g className={styles.happyEyes}>
      <polyline
        points={leftPoints}
        fill="none"
        className={styles.eyeStroke}
        strokeWidth="12"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <polyline
        points={rightPoints}
        fill="none"
        className={styles.eyeStroke}
        strokeWidth="12"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </g>
  )
}

/** Frustrated "— —" flat eye dashes. Same fade-in animation as happy
 *  eyes so the swap from regular eyes doesn't read as a hard cut. */
function FrustratedEyes() {
  return (
    <g className={styles.happyEyes}>
      <line
        x1={HAPPY_EYE_LEFT_X - FLAT_EYE_HALF_WIDTH}
        y1={FLAT_EYE_Y}
        x2={HAPPY_EYE_LEFT_X + FLAT_EYE_HALF_WIDTH}
        y2={FLAT_EYE_Y}
        className={styles.eyeStroke}
        strokeWidth="10"
        strokeLinecap="round"
      />
      <line
        x1={HAPPY_EYE_RIGHT_X - FLAT_EYE_HALF_WIDTH}
        y1={FLAT_EYE_Y}
        x2={HAPPY_EYE_RIGHT_X + FLAT_EYE_HALF_WIDTH}
        y2={FLAT_EYE_Y}
        className={styles.eyeStroke}
        strokeWidth="10"
        strokeLinecap="round"
      />
    </g>
  )
}

/** Pick the face variant for the current reaction state. The wrapping
 *  <g> exists in every branch so the eye-tracking hook always has a
 *  stable element to write its transform onto, even across reaction
 *  swaps. We intentionally do NOT set a `transform` attribute here —
 *  the hook owns it; binding from React would clobber its writes.
 *
 *  The `.eyeTrackingGroup` class adds a CSS `transition: transform` so
 *  the hook's setAttribute writes interpolate rather than snap. Same
 *  duration both for per-mousemove updates (light smoothing, feels like
 *  natural eye easing) and for the reset to center when tracking turns
 *  off — that reset is what would otherwise read as a jump. */
function FaceEyes({
  reaction,
  sleeping,
  eyeGroupRef,
}: {
  reaction: ReactionKind | null
  sleeping: boolean
  eyeGroupRef?: Ref<SVGGElement>
}) {
  let inner
  if (reaction === 'happy') inner = <HappyEyes />
  else if (reaction === 'frustrated') inner = <FrustratedEyes />
  else inner = <RestingEyes closed={sleeping} />
  return <g className={styles.eyeTurn}><g ref={eyeGroupRef} className={styles.eyeTrackingGroup}>{inner}</g></g>
}

/** Happy-reaction starburst. Radiates symmetrically regardless of facing
 *  direction. The .breathe class sets
 *  overflow:visible so rays that fall outside the 160×200 viewBox still
 *  render. Each ray is a 16-unit dash positioned 82–98 units above local
 *  origin; the outer translate moves the origin to body center (80, 109),
 *  the inner rotate spins the dash around that center. */
function HappyRays() {
  return (
    <g className={styles.happyRays}>
      {Array.from({ length: HAPPY_RAY_COUNT }).map((_, i) => (
        <line
          key={i}
          x1="0"
          y1="-82"
          x2="0"
          y2="-98"
          stroke="#FFE600"
          strokeWidth="3"
          strokeLinecap="round"
          transform={`translate(80 109) rotate(${(i * 360) / HAPPY_RAY_COUNT})`}
        />
      ))}
    </g>
  )
}

/** Sleep Z's: a stylistic cue, not anatomy. They stay where they are when
 *  the mascot faces left. */
function SleepZs() {
  return (
    <g
      fill="#C8C8C8"
      fontFamily="system-ui, sans-serif"
      fontWeight="800"
      fontSize="32"
    >
      <text x="118" y="52" className={styles.sleepZ}>z</text>
      <text
        x="142"
        y="30"
        className={`${styles.sleepZ} ${styles.sleepZDelayed}`}
        fontSize="22"
      >
        z
      </text>
    </g>
  )
}

// ─────────────────────────────────────────────────────────────────────
// Wiggle trigger: fires the celebrate wiggle when the completed-count
// counter rises, at most once per WIGGLE_COOLDOWN_MS. Local-state hook
// factored out so the component body stays focused on render logic.
// ─────────────────────────────────────────────────────────────────────

// Shortest gap between two wiggles. Completed actions can land every few
// seconds while the agent works; a rise inside the gap is skipped (not
// queued), so the wiggle stays an occasional cue.
const WIGGLE_COOLDOWN_MS = 30_000
// Matches the .wiggle animation length in Mascot.module.css.
const WIGGLE_DURATION_MS = 600

function useWiggleOnIncrease(counter: number): boolean {
  const [wiggling, setWiggling] = useState(false)
  const prev = useRef(counter)
  const lastWiggleAt = useRef(-Infinity)
  const timer = useRef<ReturnType<typeof setTimeout>>()

  useEffect(() => {
    const rose = counter > prev.current
    prev.current = counter
    if (!rose) return
    const now = Date.now()
    if (now - lastWiggleAt.current < WIGGLE_COOLDOWN_MS) return
    lastWiggleAt.current = now
    setWiggling(true)
    // Not cleared on the next counter change: a skipped rise must not cut
    // the running wiggle short or leave the class stuck on.
    timer.current = setTimeout(() => setWiggling(false), WIGGLE_DURATION_MS)
  }, [counter])

  useEffect(() => () => clearTimeout(timer.current), [])

  return wiggling
}

// ─────────────────────────────────────────────────────────────────────
// The blink of a mascot at rest
// ─────────────────────────────────────────────────────────────────────

const BLINK_MS = 180
const BLINK_EVERY_MS = 5000

/** True for the moment its eyes are shut. */
function useBlinks(on: boolean): boolean {
  const [shut, setShut] = useState(false)
  useEffect(() => {
    if (!on) return
    let open = 0
    const timer = window.setInterval(() => {
      setShut(true)
      open = window.setTimeout(() => setShut(false), BLINK_MS)
    }, BLINK_EVERY_MS)
    return () => { window.clearInterval(timer); window.clearTimeout(open); setShut(false) }
  }, [on])
  return shut
}

// ─────────────────────────────────────────────────────────────────────
// Top-level component
// ─────────────────────────────────────────────────────────────────────

export function CraftBotMascot({
  state,
  size = 140,
  completedCount = 0,
  facing = 'right',
  reaction = null,
  eyeGroupRef,
  beacon = false,
  animated = true,
  rests = false,
}: Props) {
  const wiggling = useWiggleOnIncrease(completedCount)
  const blinks = useBlinks(rests)
  const pose = getPose(state)
  const breatheClass = pose.sleeping ? styles.sleepBreathe : styles.breathe

  return (
    <div
      className={`${styles.wrapper} ${animated ? '' : styles.still} ${rests ? styles.rests : ''} ${blinks ? styles.blinks : ''}`}
      style={{ width: size, height: size, '--mascot-facing': facing === 'left' ? -1 : 1 } as CSSProperties}
      aria-hidden="true"
    >
      <div className={`${styles.float} ${wiggling ? styles.wiggle : ''}`}>
        <svg
          viewBox="0 0 160 200"
          width={size}
          height={size}
          xmlns="http://www.w3.org/2000/svg"
          className={breatheClass}
        >
          <path
            d={CHEST_D}
            className={styles.body}
            transform="translate(52,31) scale(1,0.94)"
          />
          {/* Antenna stem. The antenna's two parts (stem, and tip with its
              beacon wave) turn with the head, slide sideways while the eyes
              follow the cursor (useCursorEyeTracking), and tilt together. */}
          <g className={styles.antennaTurn}><g className={styles.antennaPart}>
            <path
              d={FOREHEAD_D}
              className={styles.antenna}
              transform="translate(52,31) scale(1,0.94)"
            />
          </g></g>
          {/* The body's edge, for a body that has nearly the page's color:
              around the square only (CHEST_D), painted after the antenna
              stem, so the line runs in front of the stem's base. It repaints
              the square over the inner half of its own stroke. */}
          <path
            className={styles.bodyOutline}
            d={CHEST_D}
            transform="translate(52,31) scale(1,0.94)"
          />
          <FaceEyes reaction={reaction} sleeping={pose.sleeping} eyeGroupRef={eyeGroupRef} />
          {/* Antenna beacon: a yellow light wave that expands from the
              antenna tip, pulsing while `beacon` is active (invisible
              otherwise). */}
          <g className={styles.antennaTurn}><g className={styles.antennaPart}>
            <circle
              className={`${styles.antennaBeacon} ${beacon ? styles.beaconPulsing : ''}`}
              cx="48"
              cy="12"
              r="4"
            />
            <path d={ANTENNA_D} className={styles.antenna} transform="translate(52,2)" />
          </g></g>

          {reaction === 'happy' && <HappyRays />}
          {pose.sleeping && state !== 'error' && <SleepZs />}
        </svg>
      </div>
    </div>
  )
}
