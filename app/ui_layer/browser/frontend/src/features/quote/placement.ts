import type { SelectionGeometry } from './quotableSelection'

const GAP = 8
const MARGIN = 8

export interface Placement {
  top: number
  left: number
}

/**
 * Where a floating box of `size` goes beside a selected passage, in viewport
 * coordinates: `above` its first line or `below` its last, on the other side
 * when the preferred one has no room in `area`, and always kept inside `area`
 * and the window. Horizontally it centers on `x`.
 */
export function placeBeside(
  passage: SelectionGeometry,
  area: DOMRect,
  size: DOMRect,
  side: 'above' | 'below',
  x: number,
): Placement {
  const above = passage.firstLine.top - GAP - size.height
  const below = passage.lastLine.bottom + GAP
  const fitsAbove = above >= area.top + MARGIN
  const fitsBelow = below + size.height <= area.bottom - MARGIN
  const preferred = side === 'above'
    ? (fitsAbove || !fitsBelow ? above : below)
    : (fitsBelow || !fitsAbove ? below : above)
  return {
    top: clamp(preferred, area.top + MARGIN, area.bottom - MARGIN - size.height),
    left: clamp(x - size.width / 2, MARGIN, window.innerWidth - MARGIN - size.width),
  }
}

/** True while any of the passage is inside `area`. */
export function inView(passage: SelectionGeometry, area: DOMRect): boolean {
  return passage.bounds.bottom > area.top && passage.bounds.top < area.bottom
}

const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(value, max))
