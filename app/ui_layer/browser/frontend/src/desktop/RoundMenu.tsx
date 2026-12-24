import { useEffect, useLayoutEffect, useState, type CSSProperties, type RefObject } from 'react'
import type { LucideIcon } from 'lucide-react'
import type { Stand } from './bridge'
import { PILL, fan, type Point } from './geometry'
import styles from './Desktop.module.css'

export interface MenuItem { key: string; label: string; icon: LucideIcon; act: () => void }

/** The last choice is back in the mascot after this. */
const FOLD_MS = 320

/** The round menu: it opens out of the mascot like a wheel, and closes back
 *  into it. `x`: the mascot's middle, from the feet point of the window. */
export function RoundMenu({ open, items, x, size, room, feet, boxRef, onClose }: {
  open: boolean
  items: MenuItem[]
  x: number
  size: number
  room: Stand
  feet: Point
  boxRef: RefObject<HTMLDivElement>
  onClose: () => void
}) {
  // Its choices stay where they are while they close, also when the mascot
  // walks on.
  const [wheel, setWheel] = useState<{ at: Point[]; hub: Point } | null>(null)
  const [out, setOut] = useState(false)
  const [chosen, setChosen] = useState<string | null>(null)
  const count = items.length

  useLayoutEffect(() => {
    if (!open) { setOut(false); return }
    setChosen(null)
    setWheel({ at: fan(count, x, size, room), hub: { x, y: -size * 0.42 } })
  }, [open, count, x, size, room])
  // Drawn closed once, so that it opens from there.
  useLayoutEffect(() => {
    if (!open || !wheel) return
    boxRef.current?.getBoundingClientRect()
    setOut(true)
  }, [open, wheel, boxRef])
  useEffect(() => {
    if (open || !wheel) return
    const timer = window.setTimeout(() => setWheel(null), FOLD_MS)
    return () => window.clearTimeout(timer)
  }, [open, wheel])

  return <div ref={boxRef} role="menu" aria-hidden={!open} className={out ? styles.wheelOpen : styles.wheel}>
    {wheel && items.map(({ key, label, icon: Icon, act }, i) => {
      const { x: left, y: top } = wheel.at[i]
      const place: CSSProperties & Record<`--${string}`, string | number> = {
        left: feet.x + left, top: feet.y + top, width: PILL.width, height: PILL.height,
        // The mascot's middle, from the choice's own corner.
        transformOrigin: `${wheel.hub.x - left}px ${wheel.hub.y - top}px`,
        '--turn': i, '--back': count - 1 - i,
      }
      return <div key={key} className={styles.spoke} style={place} data-chosen={chosen === key || undefined}>
        <button type="button" role="menuitem" className={styles.pill} data-solid={open ? '' : undefined} tabIndex={open ? 0 : -1}
          onClick={() => { if (!open) return; setChosen(key); onClose(); act() }}>
          <Icon size={15} aria-hidden="true" />{label}
        </button>
      </div>
    })}
  </div>
}
