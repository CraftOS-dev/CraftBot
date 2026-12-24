import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { Stand } from './bridge'
import { STATUS_WIDTH, statusLeft, type Point } from './geometry'
import styles from './Desktop.module.css'

/** A long text stands this long at each of its ends. */
const STANDS_MS = 1500
const PX_PER_S = 45

/** What it works on, as one of the menu's pills. A text that is too long
 *  moves to its end and comes back. (By steps: an endless animation would keep
 *  the graphics chip drawing while it stands.) */
export function StatusPill({ text, x, top, room, feet, calm }: {
  text: string
  /** The mascot's middle, and the pill's top, from the feet point. */
  x: number
  top: number
  room: Stand
  feet: Point
  /** Less motion: a long text ends in "…". */
  calm: boolean
}) {
  const pill = useRef<HTMLDivElement>(null)
  const line = useRef<HTMLSpanElement>(null)
  const [width, setWidth] = useState(0)
  /** How much of the text is not seen. */
  const [over, setOver] = useState(0)
  useLayoutEffect(() => {
    setWidth(pill.current!.offsetWidth)
    setOver(Math.max(0, line.current!.offsetWidth - line.current!.parentElement!.clientWidth))
  }, [text])

  useEffect(() => {
    const style = line.current?.style
    if (calm || over < 2 || !style) return
    const time = Math.max(500, over / PX_PER_S * 1000)
    let away = false, timer = 0
    const go = () => {
      away = !away
      style.transition = `transform ${time}ms cubic-bezier(0.4, 0.1, 0.6, 0.9)`
      style.transform = away ? `translateX(${-over}px)` : 'none'
      timer = window.setTimeout(go, time + STANDS_MS)
    }
    timer = window.setTimeout(go, STANDS_MS)
    return () => { window.clearTimeout(timer); style.transition = style.transform = '' }
  }, [text, over, calm])

  return <div ref={pill} className={styles.status} style={{ left: feet.x + statusLeft(width, x, room), top: feet.y + top, maxWidth: STATUS_WIDTH }}>
    <i aria-hidden="true" />
    <span className={calm ? styles.statusCut : styles.statusText}><span ref={line}>{text}</span></span>
  </div>
}
