import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTheme } from '../../contexts/ThemeContext'
import { buildAir, buildChristmasLandscape, CHRISTMAS_TREE_HALF_COLS, type Dot } from './christmasSceneArt'
import {
  buildSky,
  buildSkyClouds,
  SCENE_WORLD_WIDTH,
  type CloudSprite,
  type PixelLayer,
} from './draftSceneArt'
import styles from './DraftScene.module.css'

// Backdrop of the New Task hero in the Christmas update: the field of
// DraftScene under snow, with a Christmas tree, falling snow and Santa
// flying over. It takes DraftScene's place (see the import in Chat.tsx) and
// is drawn the same way: the picture surrounds the composer like a frame,
// daylight in the light theme and night in the dark theme.

/** CSS pixels per art pixel, as in DraftScene. */
const PIXEL = 4
/** Shorter panels show no scene: it would crowd the composer. */
const MIN_PANEL_HEIGHT = 680
/** One frame of the snow, of Santa's flight and of the wind. */
const TICK_MS = 100
const WIND_FRAME_SECONDS = 0.1
/** The wind's frames are painted in the background after the scene has
 *  appeared: this long after, then for at most a slice at a time. */
const WIND_PAINT_DELAY_MS = 400
const WIND_PAINT_SLICE_MS = 6
/** Art rows from the panel's center down to where the Christmas tree may
 *  begin: the composer, the playbooks under it and a margin. */
const HERO_ROWS = 27
/** Rows above the landscape strip that a full-size tree needs. */
const MAX_RISE = 41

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

export function ChristmasScene({ leaving = false }: Props) {
  const { theme } = useTheme()
  const frameRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  // Everything moves from the moment the scene appears, across redraws.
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
  // The Christmas tree stands taller than the landscape strip, up to just
  // below what stands under the composer.
  const rise = clamp(rows - landRows - Math.ceil(rows / 2) - HERO_ROWS, 0, MAX_RISE)

  const land = useMemo(() => {
    if (landRows === 0) return null
    const art = buildChristmasLandscape(landRows, rise, theme)
    return { ...art, still: toCanvas(art.still) }
  }, [landRows, rise, theme])

  // The landscape under the wind. The still landscape shows first, and the
  // sway starts once every frame is painted.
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
    const size = { cols, rows, skyRows, landRows }
    const art = buildSky(size, theme)
    const air = buildAir(size, theme, art.back)
    return { back: toCanvas(art.back), clearing: toCanvas(art.clearing), twinkles: art.twinkles, air }
  }, [cols, rows, skyRows, landRows, theme])

  useLayoutEffect(() => {
    const ctx = canvasRef.current?.getContext('2d')
    if (!ctx || !sky || !land) return
    const landTop = rows - land.still.height
    const banks = land.banks.map(bank => toSprite(bank, landTop))
    const lamps = land.twinkles.map(twinkle => ({ ...twinkle, y: twinkle.y + landTop }))

    // The canvas shows the middle of the world, which repeats on panels
    // wider than it. A narrow panel shows the landscape from further left,
    // so that the Christmas tree is whole.
    const skyLeft = Math.floor((cols - SCENE_WORLD_WIDTH) / 2)
    const landLeft = Math.max(skyLeft, CHRISTMAS_TREE_HALF_COLS - SCENE_WORLD_WIDTH / 2)
    const eachTile = (x: number, paint: (left: number) => void) => {
      for (let left = mod(x, SCENE_WORLD_WIDTH) - SCENE_WORLD_WIDTH; left < cols; left += SCENE_WORLD_WIDTH) {
        paint(left)
      }
    }
    const lights = (twinkles: typeof lamps, origin: number, seconds: number) => {
      for (const { x, y, color, period, phase, lit } of twinkles) {
        if ((seconds / period + phase) % 1 >= lit) continue
        ctx.fillStyle = cssColor(color)
        eachTile(origin + x, left => ctx.fillRect(left, y, 1, 1))
      }
    }
    const clouds = (sprites: typeof banks, origin: number, seconds: number) => {
      for (const { image, x, y, speed } of sprites) {
        eachTile(origin + x + Math.floor(speed * seconds), left => ctx.drawImage(image, left, y))
      }
    }
    const dots = (list: Dot[]) => {
      for (const { x, y, color } of list) {
        ctx.fillStyle = cssColor(color)
        ctx.fillRect(x, y, 1, 1)
      }
    }
    // Santa's team is made of a few sprites that come back all the time.
    const images = new Map<PixelLayer, HTMLCanvasElement>()
    const imageOf = (art: PixelLayer) => {
      let image = images.get(art)
      if (!image) images.set(art, image = toCanvas(art))
      return image
    }

    const draw = (seconds: number) => {
      ctx.globalCompositeOperation = 'source-over'
      ctx.clearRect(0, 0, cols, rows)
      ctx.drawImage(sky.back, 0, 0)
      lights(sky.twinkles, skyLeft, seconds)
      clouds(skyClouds, skyLeft, seconds)
      clouds(banks, landLeft, seconds)
      // Open the clear middle: the sky and the clouds dissolve around it.
      // Santa and the landscape are drawn after, so they stay whole.
      ctx.globalCompositeOperation = 'destination-out'
      ctx.drawImage(sky.clearing, 0, 0)
      ctx.globalCompositeOperation = 'source-over'
      const team = sky.air.team(seconds)
      dots(team.rein)
      for (const { art, x, y } of team.sprites) ctx.drawImage(imageOf(art), x, y)
      dots(team.sparks)
      const ground = swaying ? swaying[Math.floor(seconds / WIND_FRAME_SECONDS) % swaying.length] : land.still
      eachTile(landLeft, left => ctx.drawImage(ground, left, landTop))
      lights(lamps, landLeft, seconds)
      // Snow falls in the picture, never over the clear middle.
      ctx.globalCompositeOperation = 'source-atop'
      dots(sky.air.flakes(seconds))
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
  }, [sky, land, swaying, skyClouds, cols, rows])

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
