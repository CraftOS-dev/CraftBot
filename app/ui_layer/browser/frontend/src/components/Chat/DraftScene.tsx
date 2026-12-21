import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTheme } from '../../contexts/ThemeContext'
import {
  buildLandscape,
  buildSky,
  buildSkyClouds,
  SCENE_WORLD_WIDTH,
  type CloudSprite,
  type PixelLayer,
} from './draftSceneArt'
import styles from './DraftScene.module.css'

// Backdrop of the New Task hero, in pixel art: a sky with cumulus clouds
// and, along the bottom, a grass field with a treeline. The picture
// surrounds the composer like a frame: the sky dissolves into the page
// around a rounded clear middle. Daylight in the light theme, night in the
// dark theme. The art is painted at art resolution (draftSceneArt); the
// canvas is scaled up with crisp pixels and redrawn only when a cloud moves
// a pixel or a light blinks.

/** CSS pixels per art pixel. 4 is a whole number of device pixels at the
 *  usual display scales (100%, 125%, 150%, 175%, 200%), so the art pixels
 *  stay even squares. */
const PIXEL = 4
/** Shorter panels show no scene: it would crowd the composer. */
const MIN_PANEL_HEIGHT = 680
const TICK_MS = 100
/** How long each frame of the wind's sway over the landscape is shown. */
const WIND_FRAME_SECONDS = 0.1
/** The wind's frames are painted in the background after the scene has
 *  appeared: this long after, then for at most a slice at a time. */
const WIND_PAINT_DELAY_MS = 400
const WIND_PAINT_SLICE_MS = 6

const mod = (n: number, m: number) => ((n % m) + m) % m
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))
const cssColor = (color: number) => `#${color.toString(16).padStart(6, '0')}`

/** Art rows, for a panel `height` CSS pixels tall, of the sky above the
 *  clear middle (at the panel's center) and of the landscape. */
const skyRowsFor = (height: number) => clamp(Math.round((height * 0.175) / PIXEL), 30, 48)
const landRowsFor = (height: number) => clamp(Math.round((height * 0.21) / PIXEL), 44, 58)

function toCanvas(layer: PixelLayer): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.width = layer.width
  canvas.height = layer.height
  const image = new ImageData(layer.width, layer.height)
  image.data.set(layer.data)
  canvas.getContext('2d')?.putImageData(image, 0, 0)
  return canvas
}

/** A cloud ready to draw, `top` rows down the panel at rest. */
const toSprite = (cloud: CloudSprite, top: number) => ({
  image: toCanvas(cloud),
  x: cloud.x,
  y: cloud.y + top,
  speed: cloud.speed,
})

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

interface Props {
  /** Fades the scene out (the first message was sent). The parent unmounts
   *  it once the hero is gone. */
  leaving?: boolean
}

export function DraftScene({ leaving = false }: Props) {
  const { theme } = useTheme()
  const frameRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  // Clouds drift from the moment the scene appears, across redraws.
  const startedRef = useRef<number | null>(null)
  const [frame, setFrame] = useState({ cols: 0, rows: 0, skyRows: 0, landRows: 0 })

  useLayoutEffect(() => {
    const element = frameRef.current
    if (!element) return
    const measure = () => {
      const height = element.clientHeight
      const fits = height >= MIN_PANEL_HEIGHT
      const next = {
        cols: Math.ceil(element.clientWidth / PIXEL),
        rows: fits ? Math.ceil(height / PIXEL) : 0,
        skyRows: fits ? skyRowsFor(height) : 0,
        landRows: fits ? landRowsFor(height) : 0,
      }
      setFrame(prev =>
        prev.cols === next.cols && prev.rows === next.rows && prev.skyRows === next.skyRows &&
        prev.landRows === next.landRows
          ? prev
          : next,
      )
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const { cols, rows, skyRows, landRows } = frame

  // Three parts, each rebuilt only when what it depends on changes: the
  // landscape and the clouds with their own heights, the sky (and the clear
  // middle cut out of it) with the size of the panel.
  const land = useMemo(() => {
    if (landRows === 0) return null
    const art = buildLandscape(landRows, theme)
    return { ...art, still: toCanvas(art.still) }
  }, [landRows, theme])

  // The landscape under the wind. Opening New Task never waits on these:
  // the still landscape shows first, and the sway starts once every frame
  // is painted (about a second later).
  const [windFrames, setWindFrames] = useState<{ of: typeof land; frames: HTMLCanvasElement[] } | null>(null)
  useEffect(() => {
    if (!land || prefersReducedMotion()) return
    const frames: HTMLCanvasElement[] = []
    let timer = 0
    const paintSome = () => {
      const until = performance.now() + WIND_PAINT_SLICE_MS
      do {
        frames.push(toCanvas(land.paintWindFrame(frames.length)))
      } while (frames.length < land.windFrames && performance.now() < until)
      if (frames.length < land.windFrames) timer = window.setTimeout(paintSome, 16)
      else setWindFrames({ of: land, frames })
    }
    timer = window.setTimeout(paintSome, WIND_PAINT_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [land])
  // Frames painted for an earlier theme or size are not this landscape's.
  const swaying = windFrames?.of === land ? windFrames.frames : null

  const skyClouds = useMemo(
    () => (skyRows === 0 ? [] : buildSkyClouds(skyRows, theme).map(cloud => toSprite(cloud, 0))),
    [skyRows, theme],
  )

  const sky = useMemo(() => {
    if (rows === 0) return null
    const art = buildSky({ cols, rows, skyRows, landRows }, theme)
    return { back: toCanvas(art.back), clearing: toCanvas(art.clearing), twinkles: art.twinkles }
  }, [cols, rows, skyRows, landRows, theme])

  useLayoutEffect(() => {
    const ctx = canvasRef.current?.getContext('2d')
    if (!ctx || !sky || !land) return
    const landTop = rows - landRows
    const clouds = [...skyClouds, ...land.banks.map(bank => toSprite(bank, landTop))]
    const stars = sky.twinkles
    const fireflies = land.twinkles.map(twinkle => ({ ...twinkle, y: twinkle.y + landTop }))
    const twinkles = [...stars, ...fireflies]

    // The canvas shows the middle of the world, which repeats on panels
    // wider than it.
    const origin = Math.floor((cols - SCENE_WORLD_WIDTH) / 2)
    const eachTile = (x: number, paint: (left: number) => void) => {
      for (let left = mod(origin + x, SCENE_WORLD_WIDTH) - SCENE_WORLD_WIDTH; left < cols; left += SCENE_WORLD_WIDTH) {
        paint(left)
      }
    }

    let drawn = ''
    const draw = (seconds: number) => {
      const shifts = clouds.map(cloud => Math.floor(cloud.speed * seconds))
      const lit = twinkles.map(twinkle => (seconds / twinkle.period + twinkle.phase) % 1 < twinkle.lit)
      // The grass and the trees sway: the wind's frames in turn.
      const wind = swaying ? Math.floor(seconds / WIND_FRAME_SECONDS) % swaying.length : -1
      const state = `${shifts.join()}|${lit.map(Number).join('')}|${wind}`
      if (state === drawn) return
      drawn = state

      const lights = (from: number, to: number) => {
        for (let i = from; i < to; i++) {
          if (!lit[i]) continue
          ctx.fillStyle = cssColor(twinkles[i].color)
          eachTile(twinkles[i].x, left => ctx.fillRect(left, twinkles[i].y, 1, 1))
        }
      }
      ctx.globalCompositeOperation = 'source-over'
      ctx.clearRect(0, 0, cols, rows)
      ctx.drawImage(sky.back, 0, 0)
      lights(0, stars.length)
      clouds.forEach((cloud, i) => {
        eachTile(cloud.x + shifts[i], left => ctx.drawImage(cloud.image, left, cloud.y))
      })
      // Open the clear middle: the sky and the clouds dissolve around it.
      // The landscape is drawn after, so the trees stay whole.
      ctx.globalCompositeOperation = 'destination-out'
      ctx.drawImage(sky.clearing, 0, 0)
      ctx.globalCompositeOperation = 'source-over'
      const ground = swaying ? swaying[wind] : land.still
      eachTile(0, left => ctx.drawImage(ground, left, landTop))
      lights(stars.length, twinkles.length)
    }

    if (prefersReducedMotion()) {
      draw(0)
      return
    }
    startedRef.current ??= performance.now()
    const started = startedRef.current
    const tick = () => draw((performance.now() - started) / 1000)
    tick()
    const timer = window.setInterval(tick, TICK_MS)
    return () => window.clearInterval(timer)
  }, [sky, land, swaying, skyClouds, cols, rows, landRows])

  return (
    <div
      ref={frameRef}
      className={`${styles.scene}${leaving ? ` ${styles.leaving}` : ''}`}
      aria-hidden="true"
    >
      {rows > 0 && (
        <canvas
          ref={canvasRef}
          className={styles.canvas}
          width={cols}
          height={rows}
          style={{ width: cols * PIXEL, height: rows * PIXEL }}
        />
      )}
    </div>
  )
}
