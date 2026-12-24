import { useEffect, type RefObject } from 'react'

// Eye-track range. Eyes shift at most ±MAX_OFFSET_X px horizontally and
// ±MAX_OFFSET_Y px vertically. The amount is mapped linearly from cursor
// distance, clamped at MAX_DIST (after which the eyes are pinned at the
// extreme — keeps the look believable when the cursor is far off-screen).
const MAX_OFFSET_X = 4
const MAX_OFFSET_Y = 3
const MAX_DIST = 250

// The antenna moves with the gaze too, horizontally only and the opposite
// way: the eyes sit on the front face, ahead of the axis the head turns
// around, and the antenna stands behind it, so when the face turns toward
// the cursor the antenna swings away. At most ±ANTENNA_MAX_OFFSET_X.
const ANTENNA_MAX_OFFSET_X = 2.5

// With the cursor at the mascot itself those shifts are too small to see: it
// turns its whole face to the cursor instead, and looks further. Both reach
// their most at this share of the mascot's height from the middle of its face.
const TURN_REACH = 0.75
const NEAR_OFFSET_X = 7
const NEAR_OFFSET_Y = 11
/** The middle of its eyes, from the top of its picture. */
const EYES_AT = 0.59

interface Options {
  /** When false, the hook detaches its listeners and resets the eye
   *  transform to identity. Driven by useMascotBehavior.isEyeTracking. */
  enabled: boolean
  /** When given, the face turns to the cursor as well. Called with the side
   *  it faced last when that ends, to go on facing it. */
  onTurn?: (facing: 'left' | 'right') => void
}

/** Drives the eye-tracking idle animation: while enabled, the mascot's
 *  eyes shift toward the user's cursor position, and its antenna slides
 *  the opposite way by a smaller amount (via --mascot-antenna-x on the
 *  <svg> that holds the eye group; CraftBotMascot's .antennaPart reads it).
 *  With `onTurn` it sets --mascot-turn there too: from -1 (its face to the
 *  left) over 0 (to the front) to 1 (to the right).
 *
 *  Implementation note: this hook deliberately bypasses React state and
 *  writes the SVG `transform` attribute directly. Eye tracking fires on
 *  every mousemove (10s–100s of times per second) and routing each
 *  update through React would re-render the whole mascot subtree for a
 *  tiny visual delta. Direct DOM writes keep the cost at ~one
 *  setAttribute per mousemove with zero virtual-DOM churn.
 *
 *  Trade-off: the JSX must NOT set its own `transform` attribute on the
 *  eyeGroup element — that would clobber the hook's writes on every
 *  React render. The component contract is "give me a ref to a bare g
 *  element and I'll own its transform". */
export function useCursorEyeTracking(
  mascotRef: RefObject<HTMLElement>,
  eyeGroupRef: RefObject<SVGGElement>,
  { enabled, onTurn }: Options,
): void {
  useEffect(() => {
    let turn = 0
    const reset = () => {
      const g = eyeGroupRef.current
      if (!g) return
      g.setAttribute('transform', 'translate(0 0)')
      setAntennaShift(g, 0)
      g.ownerSVGElement?.style.removeProperty('--mascot-turn')
    }

    if (!enabled) {
      reset()
      return
    }

    // Initial reset — when tracking just turned on, start from center
    // and let the first mousemove pull the eyes toward the cursor. The
    // alternative (waiting for a mousemove before any visible change)
    // can leave stale offsets from a previous tracking session.
    reset()

    const update = (clientX: number, clientY: number) => {
      const el = mascotRef.current
      const g = eyeGroupRef.current
      if (!el || !g) return
      const rect = el.getBoundingClientRect()
      const dx = clientX - (rect.left + rect.width / 2)
      if (onTurn) {
        const reach = rect.height * TURN_REACH
        const dy = clientY - (rect.top + rect.height * EYES_AT)
        turn = clamp(dx / reach, -1, 1)
        g.ownerSVGElement?.style.setProperty('--mascot-turn', turn.toFixed(3))
        g.setAttribute('transform', `translate(${turn * NEAR_OFFSET_X} ${clamp(dy / reach, -1, 1) * NEAR_OFFSET_Y})`)
        return
      }
      const dy = clientY - (rect.top + rect.height / 2)
      const ox = clamp((dx / MAX_DIST) * MAX_OFFSET_X, -MAX_OFFSET_X, MAX_OFFSET_X)
      const oy = clamp((dy / MAX_DIST) * MAX_OFFSET_Y, -MAX_OFFSET_Y, MAX_OFFSET_Y)
      g.setAttribute('transform', `translate(${ox} ${oy})`)
      setAntennaShift(g, -(ox / MAX_OFFSET_X) * ANTENNA_MAX_OFFSET_X)
    }

    const onMove = (e: MouseEvent) => update(e.clientX, e.clientY)
    window.addEventListener('mousemove', onMove, { passive: true })
    return () => {
      window.removeEventListener('mousemove', onMove)
      if (turn) onTurn?.(turn < 0 ? 'left' : 'right')
      reset()
    }
  }, [enabled, onTurn, mascotRef, eyeGroupRef])
}

/** Publish the antenna's horizontal shift (SVG user units) on the mascot's
 *  <svg>. React never binds a style on that element, so the write sticks. */
function setAntennaShift(eyeGroup: SVGGElement, x: number): void {
  eyeGroup.ownerSVGElement?.style.setProperty('--mascot-antenna-x', `${x}px`)
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}
