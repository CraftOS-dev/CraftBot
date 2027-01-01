import { useLayoutEffect, useState, type RefObject } from 'react'

const MARGIN = 8
const GAP = 6

/**
 * Where a submenu of the "+" menu opens: beside its row (the parent of
 * `root`), on the side that has room, and always inside the window.
 */
export function useSubmenuPlacement(open: boolean, root: RefObject<HTMLElement>, wanted: { width: number; height: number }) {
  const { width: wantedWidth, height: wantedHeight } = wanted
  const [placement, setPlacement] = useState({ left: 0, top: 0, maxHeight: wantedHeight })
  useLayoutEffect(() => {
    if (!open) return
    const position = () => {
      const anchor = root.current?.parentElement?.getBoundingClientRect()
      if (!anchor) return
      const width = Math.min(wantedWidth, window.innerWidth - 2 * MARGIN)
      const maxHeight = Math.min(wantedHeight, window.innerHeight - 2 * MARGIN)
      const height = Math.min(root.current?.scrollHeight || wantedHeight, maxHeight)
      const right = anchor.right + GAP
      const left = right + width <= window.innerWidth - MARGIN ? right : Math.max(MARGIN, anchor.left - width - GAP)
      setPlacement({ left, top: Math.max(MARGIN, Math.min(anchor.top, window.innerHeight - height - MARGIN)), maxHeight })
    }
    position()
    window.addEventListener('resize', position)
    return () => window.removeEventListener('resize', position)
  }, [open, root, wantedWidth, wantedHeight])
  return placement
}
