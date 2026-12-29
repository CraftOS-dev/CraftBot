import { useEffect, useState, type RefObject } from 'react'
import type { Point } from './geometry'

// How the mascot hangs from the hand that drags it. It is held near its
// head: its body trails behind the hand, swings on when the hand stops, is
// pulled long when it is lifted fast, and its antenna whips after it. Let go,
// it is upright at once, for its landing. The program moves the window and
// says how fast; everything here is in page pixels and seconds, measured from
// the point between its feet.

/** One springy number: `at` goes to where it is pulled, over it, and back. */
interface Spring { at: number; speed: number }
export interface Swing {
  /** The body around the hand, radians; above zero its feet are to the left. */
  tilt: Spring
  /** How much longer (above zero) or shorter it is than at rest. */
  stretch: Spring
  /** The antenna, degrees. */
  antenna: Spring
}

export const hanging = (): Swing => ({ tilt: { at: 0, speed: 0 }, stretch: { at: 0, speed: 0 }, antenna: { at: 0, speed: 0 } })

/** `beat`: swings per second. `damping`: 1 comes to rest without a swing. */
function pull(spring: Spring, to: number, beat: number, damping: number, dt: number) {
  const w = beat * 2 * Math.PI
  spring.speed += (w * w * (to - spring.at) - 2 * damping * w * spring.speed) * dt
  spring.at += spring.speed * dt
}

/** `hang`: its tilt with the hand still; null when no hand has it. */
export function swing(s: Swing, speed: Point, hang: number | null, dt: number) {
  if (hang === null) {
    pull(s.tilt, 0, 4.5, 1, dt)
    pull(s.antenna, 0, 4.5, 1, dt)
    return
  }
  pull(s.tilt, hang + 0.95 * Math.tanh(speed.x / 1300), 1.7, 0.13, dt)
  pull(s.stretch, 0.05 + 0.12 * Math.tanh(-speed.y / 1400), 3.4, 0.26, dt)
  pull(s.antenna, Math.max(-26, Math.min(26, -4.2 * s.tilt.speed)), 3.2, 0.2, dt)
}

const restsAt = ({ at, speed }: Spring, near: number) => Math.abs(at) < near && Math.abs(speed) < near * 12
const atRest = (s: Swing) => restsAt(s.tilt, 0.004) && restsAt(s.antenna, 0.3)

/** The body as CSS draws it, around the point between its feet. */
export function drawn(s: Swing, hold: Point): string {
  const long = 1 + Math.max(-0.2, Math.min(0.25, s.stretch.at))
  return `translate(${hold.x}px, ${hold.y}px) rotate(${s.tilt.at.toFixed(4)}rad) scale(${(1 / long).toFixed(4)}, ${long.toFixed(4)}) translate(${-hold.x}px, ${-hold.y}px)`
}

/** Where the hand holds a mascot of `size` that was taken at `at`: at its head,
 *  so there is a body to dangle. */
export const holdOf = (at: Point, size: number): Point => ({
  x: Math.max(-0.28 * size, Math.min(0.28 * size, at.x)), y: Math.max(-0.88 * size, Math.min(-0.64 * size, at.y)),
})
/** Held beside its middle, it hangs askew. */
export const hangOf = (hold: Point, size: number) => -0.45 * Math.atan2(hold.x, 0.32 * size)

const STEP_S = 1 / 240

/** Swings the mascot in `body`, whose transform-origin is between its feet.
 *  `calm`: it only says where the hand holds it. */
class Swinger {
  private now = hanging()
  private hold: Point = { x: 0, y: 0 }
  private hang: number | null = null
  private speed: Point = { x: 0, y: 0 }
  private frame = 0
  private at = 0
  private left = 0

  constructor(private body: RefObject<HTMLElement>, private calm: boolean) {}

  /** A hand took it at `at`; returns where that hand has it from now on. */
  take(at: Point, size: number): Point {
    this.hold = holdOf(at, size)
    this.hang = hangOf(this.hold, size)
    this.speed = { x: 0, y: 0 }
    this.go()
    return this.hold
  }
  /** The hand moves this fast. */
  moved(speed: Point) { this.speed = speed }
  /** It stands up straight. Its landing starts stretched as it hung. */
  letGo() {
    this.hang = null
    this.now.stretch = { at: 0, speed: 0 }
    this.now.tilt.speed = 0
  }
  stop() { cancelAnimationFrame(this.frame); this.frame = 0 }

  private go() {
    if (this.frame || this.calm) return
    this.at = performance.now()
    this.left = 0
    this.frame = requestAnimationFrame(this.draw)
  }
  private draw = (time: number) => {
    this.left = Math.min(0.1, this.left + Math.max(0, time - this.at) / 1000)
    this.at = time
    for (; this.left >= STEP_S; this.left -= STEP_S) swing(this.now, this.speed, this.hang, STEP_S)
    const over = this.hang === null && atRest(this.now)
    if (over) this.now = hanging()
    const style = this.body.current?.style
    style?.setProperty('transform', over ? null : drawn(this.now, this.hold))
    style?.setProperty('--mascot-antenna-tilt', over ? null : `${this.now.antenna.at.toFixed(2)}deg`)
    this.frame = over ? 0 : requestAnimationFrame(this.draw)
  }
}

export function useSwing(body: RefObject<HTMLElement>, calm: boolean): Swinger {
  const [swinger] = useState(() => new Swinger(body, calm))
  useEffect(() => () => swinger.stop(), [swinger])
  return swinger
}
