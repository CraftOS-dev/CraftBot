import { useEffect, useLayoutEffect, useState } from 'react'
import type { CSSProperties, RefObject } from 'react'

const MENU_MAX_HEIGHT = 360
const GAP = 4

/**
 * Fixed-position placement for a menu portalled to <body>, so a scrolling
 * settings pane never clips it: under the anchor, or over it when there is
 * more room above, as wide as the anchor (at least `minWidth`). Follows the
 * page while it scrolls or resizes, and calls `onDismiss` on a mouse press
 * outside the anchor and the menu.
 */
export function useAnchoredMenu(
  open: boolean,
  anchorRef: RefObject<HTMLElement>,
  menuRef: RefObject<HTMLElement>,
  onDismiss: () => void,
  minWidth = 240,
): CSSProperties {
  const [style, setStyle] = useState<CSSProperties>({})

  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const r = anchorRef.current?.getBoundingClientRect()
      if (!r) return
      const below = window.innerHeight - r.bottom - GAP * 2
      const above = r.top - GAP * 2
      const up = below < Math.min(MENU_MAX_HEIGHT, 240) && above > below
      setStyle({
        left: r.left,
        width: Math.max(r.width, minWidth),
        maxHeight: Math.min(MENU_MAX_HEIGHT, up ? above : below),
        ...(up ? { bottom: window.innerHeight - r.top + GAP } : { top: r.bottom + GAP }),
      })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, anchorRef, minWidth])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (anchorRef.current?.contains(target) || menuRef.current?.contains(target)) return
      onDismiss()
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, anchorRef, menuRef, onDismiss])

  return style
}
