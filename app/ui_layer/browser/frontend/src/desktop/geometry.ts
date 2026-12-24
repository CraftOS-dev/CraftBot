import type { Stand } from './bridge'

// Where the round menu and the bubble go. Everything is measured from the
// point between the mascot's feet, in page pixels.

export interface Point { x: number; y: number }

/** How far the feet are above the bottom of the mascot's picture. */
export const FEET_AT = 0.935

export const PILL = { width: 104, height: 36 }
const EDGE = 8

/** The free room: the screen's, inside the window. */
export function roomOf(stand: Stand, feet: Point, size: { width: number; height: number }): Stand {
  return {
    left: Math.max(stand.left, -feet.x), top: Math.max(stand.top, -feet.y),
    right: Math.min(stand.right, size.width - feet.x), bottom: Math.min(stand.bottom, size.height - feet.y),
  }
}

/** The top left corner of each of `count` pills around a mascot at `x`,
 *  clockwise: spread evenly over the largest free arc of the smallest circle
 *  with room for them all. In a corner, where that circle would be far from
 *  the cursor, on two circles: the first half near, the others behind them. */
export function fan(count: number, x: number, mascot: number, room: Stand): Point[] {
  const { width: w, height: h } = PILL
  const isFree = (p: Point) =>
    p.x >= room.left + EDGE && p.y >= room.top + EDGE && p.x + w <= room.right - EDGE && p.y + h <= room.bottom - 2 &&
    !(p.x < x + mascot * 0.4 && p.x + w > x - mascot * 0.4 && p.y < 4 && p.y + h > -mascot * 0.94)
  const apart = (pills: Point[]) => pills.every((a, i) => pills.every((b, j) => j <= i || Math.abs(a.x - b.x) > w + 5 || Math.abs(a.y - b.y) > h + 6))

  const STEPS = 120
  const ring = (n: number, r: number): Point[] | null => {
    const at = (step: number): Point => {
      const angle = (step / STEPS) * 2 * Math.PI - Math.PI / 2
      return { x: x + Math.cos(angle) * (mascot * 0.5 + 92) * r - w / 2, y: -mascot * 0.42 + Math.sin(angle) * (mascot * 0.5 + 50) * r - h / 2 }
    }
    const free = Array.from({ length: STEPS }, (_, i) => isFree(at(i)))
    if (free.every(Boolean)) return Array.from({ length: n }, (_, i) => at(i * (STEPS / n)))
    let from = 0, length = 0
    for (let i = 0; i < STEPS; i++) {
      let run = 0
      while (run < STEPS && free[(i + run) % STEPS]) run++
      if (run > length) { length = run; from = i }
    }
    if (length < n) return null
    const pills = Array.from({ length: n }, (_, i) => at(from + i * ((length - 1) / (n - 1))))
    return pills.every(isFree) && apart(pills) ? pills : null
  }

  for (let r = 1; r < 1.9; r += 0.06) {
    const pills = ring(count, r)
    if (pills) return pills
  }
  const near = Math.ceil(count / 2)
  for (let r = 1; r < 3; r += 0.06) {
    const first = ring(near, r)
    if (!first) continue
    for (let further = r + 0.3; further < 5; further += 0.06) {
      const second = ring(count - near, further)
      if (second && apart([...first, ...second])) return [...first, ...second]
    }
  }
  // No screen is this small; still, every choice stays reachable.
  return Array.from({ length: count }, (_, i) => ({ x: x + mascot / 2 + EDGE, y: -mascot - i * (h + 6) }))
}

/** The status pill: as high as the menu's, and as wide as its text up to this. */
export const STATUS_WIDTH = 220
/** Clear of the antenna at the top of a hop. */
const OVER_HEAD = 30

/** Its top: over the mascot and the open menu's `pills`, else under them; null
 *  when there is no room for it on the screen. */
export function statusTop(mascot: number, room: Stand, pills: Point[]): number | null {
  const over = Math.min(-mascot * FEET_AT - OVER_HEAD, ...pills.map(p => p.y - EDGE)) - PILL.height
  if (over >= room.top + EDGE) return over
  const under = Math.max(0, ...pills.map(p => p.y + PILL.height)) + EDGE
  return under + PILL.height <= room.bottom - 2 ? under : null
}

/** Its left edge: around the mascot's middle, and on the screen. */
export const statusLeft = (width: number, x: number, room: Stand) =>
  Math.max(room.left + EDGE, Math.min(room.right - EDGE - width, x - width / 2))

interface BubblePlace {
  above: boolean
  /** The bubble's left edge. */
  left: number
  /** From the feet up (above) or down to the bubble's near edge. */
  gap: number
  maxHeight: number
  /** The tail, from the bubble's left edge. */
  tail: number
}

const GAP = 12
const MARGIN = 12

export function placeBubble(width: number, x: number, mascot: number, room: Stand): BubblePlace {
  const over = -room.top - mascot * FEET_AT - GAP - MARGIN
  const under = room.bottom - GAP - MARGIN
  const above = over >= 340 || over >= under
  const left = Math.max(room.left + MARGIN, Math.min(room.right - MARGIN - width, x - width / 2))
  return {
    above, left,
    gap: above ? mascot * FEET_AT + GAP : GAP,
    maxHeight: Math.max(120, above ? over : under),
    tail: Math.max(16, Math.min(width - 28, x - left - 6)),
  }
}
