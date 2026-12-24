// Pixel art for the New Task hero, painted into small RGBA buffers (no DOM
// here): a sky with cumulus clouds over the whole panel, a treeline and a
// grass field along its bottom, and a clear middle where the sky dissolves
// into the page, so the picture surrounds the composer like a frame.
//
// Clouds and the landscape live in a fixed "world" SCENE_WORLD_WIDTH art
// pixels wide that tiles horizontally; DraftScene shows its middle, so a
// wider panel reveals more of the same picture. Everything is seeded, so
// the picture is the same on every visit.

export type SceneTheme = 'light' | 'dark'

export interface PixelLayer {
  width: number
  height: number
  /** RGBA, row-major. */
  data: Uint8ClampedArray
}

export interface CloudSprite extends PixelLayer {
  /** World x of the left edge at time 0. */
  x: number
  /** Row of the top edge. */
  y: number
  /** Drift to the right, in art pixels per second (0 = stays put). */
  speed: number
}

/** One pixel that is lit for part of every period (night only). */
export interface Twinkle {
  x: number
  y: number
  color: number
  /** Seconds. */
  period: number
  /** 0..1 offset into the period. */
  phase: number
  /** Fraction of the period the pixel is lit. */
  lit: number
}

/** The panel, in art pixels. */
export interface SceneFrame {
  cols: number
  rows: number
  /** How thick the sky is above the clear middle, at the panel's center. */
  skyRows: number
  /** Height of the landscape along the bottom. */
  landRows: number
}

/** Panel-sized layers (not world-wide: the clear middle is centered on the
 *  panel). */
export interface SkyArt {
  /** The sky over the whole panel, with the stars and the moon at night.
   *  Opaque. */
  back: PixelLayer
  /** Opaque where the sky and the clouds are knocked out: the clear middle
   *  and the rim that dissolves into it. */
  clearing: PixelLayer
  /** Stars. x in the world, y in panel rows. */
  twinkles: Twinkle[]
}

/** The strip along the bottom of the panel. Rows count from its top. */
export interface LandscapeArt {
  /** Treeline, trees and the field with no wind. Transparent above them. */
  still: PixelLayer
  /** The same under the wind: `windFrames` frames of its sway, each painted
   *  on request (a few milliseconds apiece, so the caller can spread them
   *  out). */
  windFrames: number
  paintWindFrame: (frame: number) => PixelLayer
  /** Cloud banks that stand behind the treeline. */
  banks: CloudSprite[]
  /** Fireflies. */
  twinkles: Twinkle[]
}

export const SCENE_WORLD_WIDTH = 768

interface Palette {
  /** Top of the scene to the horizon. */
  sky: number[]
  /** Each tone list runs from the shaded side to the lit side. */
  cloud: number[]
  farTrees: number[]
  trees: number[]
  trunk: [number, number]
  /** Far field to near field. */
  grass: [number, number, number]
  shadow: number
  blades: [number, number]
  flower: number
  flowerCore: number
  daisy: number
  night?: { stars: [number, number]; moon: [number, number]; firefly: number }
}

const DAY: Palette = {
  sky: [0xe4f1fd, 0xc3dffa, 0x9ccaf5, 0x73b2ee, 0x4f9de8],
  cloud: [0xa9c5e4, 0xd2e2f3, 0xffffff],
  farTrees: [0x5a9a94, 0x6eaca1, 0x86bfae],
  trees: [0x2f7044, 0x45904a, 0x66ae4f, 0x8fcb5c],
  trunk: [0x4e3524, 0x6f4e33],
  grass: [0xa9d562, 0x8ac455, 0x6dae4b],
  shadow: 0x4f9443,
  blades: [0x3b7f3f, 0x57a247],
  flower: 0xff4f18,
  flowerCore: 0xffd84a,
  daisy: 0xffffff,
}

const NIGHT: Palette = {
  sky: [0x191a22, 0x181d30, 0x182240, 0x192850, 0x1b2f5e],
  cloud: [0x212c49, 0x2d3b60, 0x41527f],
  farTrees: [0x13213a, 0x172844, 0x1c3050],
  trees: [0x0f2430, 0x15303a, 0x1c3f44, 0x275250],
  trunk: [0x14110f, 0x221a15],
  grass: [0x24503f, 0x1d4337, 0x17372f],
  shadow: 0x122b28,
  blades: [0x0e2424, 0x183833],
  flower: 0xd24a1c,
  flowerCore: 0xe0b040,
  daisy: 0x8fa3c4,
  night: { stars: [0xe8eeff, 0x8590b8], moon: [0xf4f0d6, 0xddd8b6], firefly: 0xffd66b },
}

// ─────────────────────────────────────────────────────────────────────
// Buffers
// ─────────────────────────────────────────────────────────────────────

const mod = (n: number, m: number) => ((n % m) + m) % m
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))

function createLayer(width: number, height: number): PixelLayer {
  return { width, height, data: new Uint8ClampedArray(width * height * 4) }
}

/** World layers wrap in x (the scene tiles); sprites clip. */
function put(layer: PixelLayer, x: number, y: number, color: number, wrap: boolean) {
  if (y < 0 || y >= layer.height) return
  if (wrap) x = mod(x, layer.width)
  else if (x < 0 || x >= layer.width) return
  const i = (y * layer.width + x) * 4
  layer.data[i] = (color >> 16) & 255
  layer.data[i + 1] = (color >> 8) & 255
  layer.data[i + 2] = color & 255
  layer.data[i + 3] = 255
}

/** The color at a pixel, or -1 where nothing is painted. */
function get(layer: PixelLayer, x: number, y: number, wrap: boolean): number {
  if (y < 0 || y >= layer.height) return -1
  if (wrap) x = mod(x, layer.width)
  else if (x < 0 || x >= layer.width) return -1
  const i = (y * layer.width + x) * 4
  if (layer.data[i + 3] === 0) return -1
  return (layer.data[i] << 16) | (layer.data[i + 1] << 8) | layer.data[i + 2]
}

/** Seeded random numbers in [0, 1) (mulberry32). */
function createRng(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

// Ordered dither: the pixel-art way to blend two flat tones.
const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
const bayer = (x: number, y: number) => (BAYER[(y & 3) * 4 + (x & 3)] + 0.5) / 16

// ─────────────────────────────────────────────────────────────────────
// Piles of discs: the one shape clouds, bushes and tree crowns are made of
// ─────────────────────────────────────────────────────────────────────

interface Disc {
  x: number
  y: number
  r: number
}

/** Unit vector pointing at the light. */
interface Light {
  x: number
  y: number
}

const CLOUD_LIGHT: Light = { x: 0.24, y: -0.97 }
const TREE_LIGHT: Light = { x: 0.5, y: -0.87 }

function fillDisc(
  layer: PixelLayer, cx: number, cy: number, r: number, color: number, wrap: boolean, lastRow: number,
) {
  const y1 = Math.min(Math.ceil(cy + r), lastRow)
  for (let y = Math.floor(cy - r); y <= y1; y++) {
    for (let x = Math.floor(cx - r); x <= Math.ceil(cx + r); x++) {
      const dx = x + 0.5 - cx
      const dy = y + 0.5 - cy
      if (dx * dx + dy * dy <= r * r) put(layer, x, y, color, wrap)
    }
  }
}

/** Paints a pile once per tone. Each lighter tone uses the same discs,
 *  shrunk and moved toward the light, so the pile is lit on that side and
 *  shaded along the other in clean bands. */
function paintPile(
  layer: PixelLayer, discs: Disc[], tones: number[], light: Light, depth: number, wrap: boolean,
  lastRow = Infinity,
) {
  tones.forEach((tone, i) => {
    const k = (depth * i) / (tones.length - 1)
    for (const disc of discs) {
      fillDisc(layer, disc.x + light.x * disc.r * k, disc.y + light.y * disc.r * k, disc.r * (1 - k), tone, wrap, lastRow)
    }
  })
}

// ─────────────────────────────────────────────────────────────────────
// Clouds
// ─────────────────────────────────────────────────────────────────────

/** A heap of discs standing on y = 0 (up is negative), `width` wide and up
 *  to `height` tall: a few fat lobes under a lumpy outline, a core that
 *  fills in beneath them, and small bumps for the cauliflower edge. */
function cumulusPile(rng: () => number, left: number, width: number, height: number): Disc[] {
  const peak = 0.3 + 0.4 * rng()
  const second = peak + (rng() < 0.5 ? -0.32 : 0.32)
  const secondHeight = 0.5 + 0.3 * rng()
  const outline = (t: number) => {
    const dome = Math.pow(Math.sin(Math.PI * t), 0.55)
    const tower = Math.exp(-Math.pow((t - peak) / 0.24, 2))
    const shoulder = secondHeight * Math.exp(-Math.pow((t - second) / 0.15, 2))
    return dome * (0.42 + 0.58 * Math.max(tower, shoulder))
  }

  const discs: Disc[] = []
  // A column of discs from `top` down to the base. The lowest one sits
  // partly below the base, where it is cut off: the flat underside.
  const stack = (t: number, top: number, r: number): Disc => {
    const x = left + t * width + (rng() - 0.5) * r * 0.5
    const rest = -r * 0.7
    const first = { x, y: Math.min(-top + r, rest), r }
    discs.push(first)
    for (let y = -top + r * 2.1; y - r * 1.1 < rest; y += r * 1.1) {
      discs.push({ x, y: Math.min(y, rest), r })
    }
    return first
  }

  const tops: Disc[] = []
  const lobes = Math.max(3, Math.round(width / 5.5))
  for (let i = 0; i < lobes; i++) {
    const t = (i + 0.2 + 0.6 * rng()) / lobes
    const top = Math.max(2.4, height * outline(t) * (0.72 + 0.28 * rng()))
    tops.push(stack(t, top, clamp(top * (0.36 + 0.2 * rng()), 1.8, Math.max(2.8, height * 0.34))))
  }
  const cores = Math.max(2, Math.round(width / 3.5))
  for (let i = 0; i < cores; i++) {
    const t = (i + rng()) / cores
    const top = Math.max(2, height * outline(t) * 0.62)
    stack(t, top, clamp(top * 0.5, 1.6, Math.max(2.4, height * 0.3)))
  }
  const bumps = Math.round(width / 3)
  for (let i = 0; i < bumps; i++) {
    const parent = tops[Math.floor(rng() * tops.length)]
    const angle = -Math.PI * (0.08 + 0.84 * rng())
    const r = clamp(parent.r * (0.3 + 0.35 * rng()), 1.4, 6)
    discs.push({
      x: parent.x + Math.cos(angle) * parent.r * 0.92,
      y: Math.min(parent.y + Math.sin(angle) * parent.r * 0.92, -r * 0.7),
      r,
    })
  }
  return discs
}

/** How far a pile rises above its base at x (0 where it has nothing). */
function riseAt(discs: Disc[], x: number): number {
  let rise = 0
  for (const disc of discs) {
    const dx = Math.abs(x - disc.x)
    if (dx < disc.r) rise = Math.max(rise, Math.sqrt(disc.r * disc.r - dx * dx) - disc.y)
  }
  return rise
}

interface CloudSpec {
  /** World x of the left edge. */
  x: number
  /** Rows the flat base sits above its baseline: the horizon for the banks
   *  (negative: behind the trees), the sky's inner edge for the rest. */
  lift: number
  width: number
  height: number
  /** Smaller heaps on the face of the main one. Each is lit on top and
   *  shaded underneath, which is what gives a cumulus its inner billows. */
  billows: number
  speed: number
  seed: number
}

function buildCloud(spec: CloudSpec, baseline: number, tones: number[]): CloudSprite {
  const rng = createRng(spec.seed)
  const body = cumulusPile(rng, 0, spec.width, spec.height)
  const billows: { lift: number; discs: Disc[] }[] = []
  for (let i = 0; i < spec.billows; i++) {
    const width = spec.width * (0.2 + 0.24 * rng())
    const height = spec.height * (0.2 + 0.2 * rng())
    const left = spec.width * 0.04 + rng() * (spec.width * 0.92 - width)
    // Anywhere on the body's face, as long as the billow's top stays inside it.
    const room = riseAt(body, left + width / 2) - height * 1.2
    const lift = room > 0 ? Math.round(rng() * room) : 0
    const discs = cumulusPile(rng, left, width, height).map(disc => ({ ...disc, y: disc.y - lift }))
    billows.push({ lift, discs })
  }
  // Higher billows are further back.
  billows.sort((a, b) => b.lift - a.lift)
  const piles = [body, ...billows.map(billow => billow.discs)]

  let left = Infinity
  let right = -Infinity
  let top = Infinity
  for (const disc of piles.flat()) {
    left = Math.min(left, disc.x - disc.r)
    right = Math.max(right, disc.x + disc.r)
    top = Math.min(top, disc.y - disc.r)
  }
  const originX = Math.floor(left) - 1
  const height = Math.ceil(-top) + 1
  const sprite = createLayer(Math.ceil(right) + 1 - originX, height)
  for (const pile of piles) {
    const local = pile.map(disc => ({ x: disc.x - originX, y: disc.y + height, r: disc.r }))
    paintPile(sprite, local, tones, CLOUD_LIGHT, 0.28, false, height - 1)
  }
  return {
    ...sprite,
    x: Math.round(spec.x) + originX,
    y: Math.round(baseline - spec.lift) - height,
    speed: spec.speed,
  }
}

/** The landscape's clouds: big banks that stand behind the treeline and
 *  stay put. Positions are offsets from the middle of the world. */
const BANKS: CloudSpec[] = [
  { x: -372, lift: -4, width: 74, height: 27, billows: 3, speed: 0, seed: 41 },
  { x: -238, lift: -4, width: 98, height: 38, billows: 5, speed: 0, seed: 12 },
  { x: -124, lift: -3, width: 52, height: 15, billows: 1, speed: 0, seed: 77 },
  { x: 42, lift: -4, width: 120, height: 54, billows: 7, speed: 0, seed: 7 },
  { x: 246, lift: -4, width: 86, height: 32, billows: 4, speed: 0, seed: 29 },
]

/** The sky thickness SKY_CLOUDS is laid out for; others scale it. */
const SKY_ROWS = 34

/** The clouds along the top of the panel: heaps with their bases above the
 *  sky's dissolving edge (the tallest run off the top) and small puffs
 *  between them. All drift, the puffs faster. */
const SKY_CLOUDS: CloudSpec[] = [
  { x: -352, lift: 12, width: 64, height: 22, billows: 3, speed: 0.06, seed: 17 },
  { x: -170, lift: 11, width: 84, height: 30, billows: 5, speed: 0.05, seed: 23 },
  { x: 22, lift: 13, width: 58, height: 19, billows: 3, speed: 0.07, seed: 51 },
  { x: 176, lift: 11, width: 92, height: 33, billows: 6, speed: 0.05, seed: 67 },
  { x: -262, lift: 20, width: 26, height: 8, billows: 1, speed: 0.14, seed: 3 },
  { x: -58, lift: 22, width: 30, height: 9, billows: 1, speed: 0.22, seed: 58 },
  { x: 112, lift: 24, width: 22, height: 7, billows: 1, speed: 0.16, seed: 91 },
  { x: 296, lift: 19, width: 36, height: 10, billows: 1, speed: 0.2, seed: 64 },
  { x: 352, lift: 25, width: 18, height: 6, billows: 1, speed: 0.18, seed: 35 },
]

// ─────────────────────────────────────────────────────────────────────
// Sky
// ─────────────────────────────────────────────────────────────────────

/** The sky's tones run from pale at the edge of the clear middle to deep
 *  at the edges of the panel. Depth is measured in sky thicknesses: 0 on
 *  the edge of the clear middle, 1 at the top edge of the panel above its
 *  center and at the horizon below its center. Below the first stop the
 *  palest tone dissolves into the page; each stop is where one tone gives
 *  way to the next. */
const SKY_STOPS = [0.34, 0.52, 0.7, 0.88]

/** The clear middle is wider than the panel, so it runs off both sides: the
 *  sky above it and the landscape's sky below it curve toward each other
 *  at the sides without joining. Its width as a multiple of the panel's,
 *  the least it spans (the composer's column and a margin), and its
 *  roundness (2 is an ellipse, higher is boxier). */
const CLEAR_WIDTH = 1.15
const MIN_CLEAR_HALF_COLS = 113
const CLEAR_POWER = 2.4

/** The depth of every pixel of the panel (negative inside the clear
 *  middle), row-major, and for every row the sky thickness its depths are
 *  measured in: the sky above the clear middle for the rows above its
 *  center, the landscape's sky for the rows below. The two halves only meet
 *  inside the clear middle, which runs off both sides of the panel. */
function skyDepths(frame: SceneFrame): { depths: Float32Array; thickness: Float32Array } {
  const { cols, rows, skyRows, landRows } = frame
  const cx = cols / 2
  const cy = (skyRows + rows - landRows) / 2
  const halfHeight = Math.max(1, (rows - landRows - skyRows) / 2)
  const halfWidth = Math.max((cols / 2) * CLEAR_WIDTH, MIN_CLEAR_HALF_COLS)
  const depths = new Float32Array(cols * rows)
  const thickness = new Float32Array(rows)
  for (let y = 0; y < rows; y++) {
    thickness[y] = y + 0.5 < cy ? skyRows : horizonOf(landRows)
    const v = Math.pow(Math.abs(y + 0.5 - cy) / halfHeight, CLEAR_POWER)
    for (let x = 0; x < cols; x++) {
      const h = Math.pow(Math.abs(x + 0.5 - cx) / halfWidth, CLEAR_POWER)
      depths[y * cols + x] = ((Math.pow(h + v, 1 / CLEAR_POWER) - 1) * halfHeight) / thickness[y]
    }
  }
  return { depths, thickness }
}

/** Bands of sky that follow the clear middle's outline, dithered into
 *  each other (over about six rows above and below it), so the sky deepens
 *  gradually from the clear middle outward. */
function paintSky(layer: PixelLayer, depths: Float32Array, thickness: Float32Array, tones: number[]) {
  for (let y = 0; y < layer.height; y++) {
    const soft = 3 / thickness[y]
    for (let x = 0; x < layer.width; x++) {
      const depth = depths[y * layer.width + x]
      let band = 0
      while (band < SKY_STOPS.length && depth >= SKY_STOPS[band] + soft) band++
      const mix = band < SKY_STOPS.length ? (depth - (SKY_STOPS[band] - soft)) / (2 * soft) : 0
      put(layer, x, y, tones[bayer(x, y) < mix ? band + 1 : band], false)
    }
  }
}

/** The clear middle and the dissolve around it, for knocking out the sky
 *  and the clouds. */
function buildClearing(cols: number, rows: number, depths: Float32Array): PixelLayer {
  const clearing = createLayer(cols, rows)
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < cols; x++) {
      const depth = depths[y * cols + x]
      const keep = depth <= 0 ? 0 : Math.pow(depth / SKY_STOPS[0], 1.4)
      if (bayer(x, y) >= keep) put(clearing, x, y, 0, false)
    }
  }
  return clearing
}

/** Rows of sky the stars are scattered over (taller than any panel, so the
 *  same stars stay put when the panel is resized). */
const STAR_ROWS = 340

/** Stars above the horizon and the moon, on a panel-sized layer whose
 *  column `origin` is world x 0. */
function paintNightSky(
  layer: PixelLayer, origin: number, horizon: number, skyRows: number,
  night: NonNullable<Palette['night']>, twinkles: Twinkle[],
) {
  // Every copy of a world position that falls on the panel.
  const eachCopy = (x: number, paint: (column: number) => void) => {
    for (let column = mod(origin + x, SCENE_WORLD_WIDTH) - SCENE_WORLD_WIDTH; column < layer.width; column += SCENE_WORLD_WIDTH) {
      paint(column)
    }
  }
  const star = (x: number, y: number, color: number) => eachCopy(x, column => put(layer, column, y, color, false))

  const rng = createRng(5)
  const [bright, dim] = night.stars
  for (let i = 0; i < 520; i++) {
    const x = Math.floor(rng() * SCENE_WORLD_WIDTH)
    const y = Math.floor(rng() * STAR_ROWS)
    const kind = rng()
    const flicker = rng()
    const period = 4 + rng() * 5
    const phase = rng()
    if (y > horizon - 4) continue
    if (kind < 0.06) {
      // A larger star: a bright core with four dim points.
      star(x, y, bright)
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) star(x + dx, y + dy, dim)
    } else {
      star(x, y, kind < 0.36 ? bright : dim)
      if (flicker < 0.14) twinkles.push({ x, y, color: bright, period, phase, lit: 0.4 })
    }
  }

  // The moon, in a gap between the clouds along the top.
  const [moon, crater] = night.moon
  const my = Math.max(9, skyRows * 0.34)
  eachCopy(SCENE_WORLD_WIDTH / 2 + 152, mx => {
    fillDisc(layer, mx, my, 6.5, moon, false, Infinity)
    for (const [dx, dy, r] of [[-2.5, -1.5, 1.5], [2, 2.5, 1.1], [2.5, -3, 0.8]]) {
      fillDisc(layer, mx + dx, my + dy, r, crater, false, Infinity)
    }
  })
}

// ─────────────────────────────────────────────────────────────────────
// Wind
// ─────────────────────────────────────────────────────────────────────

/** The landscape is painted once per frame of a slow sway: a wave of wind
 *  that travels across the field. It is a light breeze: a blade of grass
 *  or the edge of a crown gives by one pixel as the wave passes, and
 *  nothing more. Many frames, so the wave moves on a few pixels at a time
 *  and only a little changes from one frame to the next. */
const WIND_FRAMES = 32

/** Art pixels from one crest of the wave to the next. The world is a whole
 *  number of waves wide, so the scene still tiles. */
const WIND_WAVE = 96

/** How hard the wind pushes whatever stands at world x: -1 to 1. */
type Wind = (x: number) => number

const STILL: Wind = () => 0
const windFrame = (frame: number): Wind => x =>
  Math.sin(2 * Math.PI * (frame / WIND_FRAMES - x / WIND_WAVE))

/** The most the wind moves the top of a tree crown, the tip of a tall
 *  blade of grass and the head of a flower, in art pixels. Under one, so
 *  only the tallest give, and only at the crest of the wave. */
const TREE_SWAY = 0.6
const GRASS_SWAY = 0.8
const FLOWER_SWAY = 0.6

// ─────────────────────────────────────────────────────────────────────
// Trees
// ─────────────────────────────────────────────────────────────────────

/** A round crown: a solid middle with lumps around its edge. */
function crown(rng: () => number, cx: number, cy: number, rx: number, ry: number): Disc[] {
  const discs: Disc[] = [{ x: cx, y: cy, r: Math.min(rx, ry) * 0.72 }]
  const lumps = Math.round((rx + ry) * 0.9)
  for (let i = 0; i < lumps; i++) {
    const angle = rng() * Math.PI * 2
    const reach = 0.45 + 0.4 * rng()
    discs.push({
      x: cx + Math.cos(angle) * rx * reach,
      y: cy + Math.sin(angle) * ry * reach,
      r: Math.min(rx, ry) * (0.26 + 0.2 * rng()),
    })
  }
  return discs
}

/** Leaf texture: a scatter of single pixels one tone lighter or darker. */
function speckle(
  layer: PixelLayer, rng: () => number, cx: number, cy: number, rx: number, ry: number, tones: number[],
) {
  for (let y = Math.floor(cy - ry - 2); y <= cy + ry + 2; y++) {
    for (let x = Math.floor(cx - rx - 2); x <= cx + rx + 2; x++) {
      const tone = tones.indexOf(get(layer, x, y, true))
      const roll = rng()
      if (tone < 0) continue
      if (tone > 0 && roll < 0.13) put(layer, x, y, tones[tone - 1], true)
      else if (tone < tones.length - 1 && roll > 0.9) put(layer, x, y, tones[tone + 1], true)
    }
  }
}

function paintTree(
  layer: PixelLayer, rng: () => number, x: number, ground: number, rx: number, ry: number, trunk: number,
  pal: Palette, wind: Wind,
) {
  const cy = ground - trunk - ry * 0.82
  if (trunk > 0) {
    // Shadow on the grass, then the trunk (lit on the right).
    for (let dx = -Math.round(rx * 0.9); dx <= Math.round(rx * 0.9); dx++) {
      put(layer, x + dx, ground, pal.shadow, true)
      if (Math.abs(dx) < rx * 0.6) put(layer, x + dx, ground + 1, pal.shadow, true)
    }
    for (let y = Math.round(cy); y <= ground; y++) {
      put(layer, x - 1, y, pal.trunk[0], true)
      put(layer, x, y, pal.trunk[1], true)
    }
  }
  // The crown leans with the wind: its top moves, its foot stays put.
  const push = wind(x) * TREE_SWAY
  const discs = crown(rng, x, cy, rx, ry).map(disc => ({
    ...disc,
    x: disc.x + push * clamp((cy + ry - disc.y) / (2 * ry), 0, 1),
  }))
  paintPile(layer, discs, pal.trees, TREE_LIGHT, 0.46, true)
  speckle(layer, rng, x, cy, rx, ry, pal.trees)
}

/** World x (from the middle) of the trees that stand alone in the field. */
const FIELD_TREES = [
  { x: -300, rx: 9, ry: 10, trunk: 5, drop: 3 },
  { x: -64, rx: 11.5, ry: 12.5, trunk: 6, drop: 4 },
  { x: 198, rx: 8, ry: 8.5, trunk: 4, drop: 2 },
]

function paintTreeline(layer: PixelLayer, horizon: number, pal: Palette, wind: Wind) {
  const width = layer.width
  const middle = width / 2

  // Far, hazy band: low and continuous.
  const far = createRng(11)
  const haze: Disc[] = []
  for (let x = 0; x < width; ) {
    const r = 1.8 + far() * 3.4
    haze.push({ x, y: horizon - r * 0.35 + far() * 1.2, r })
    x += r * (0.7 + far() * 0.9)
  }
  paintPile(layer, haze, pal.farTrees, TREE_LIGHT, 0.4, true)

  // Nearer row: groups of round trees with open field between them, kept
  // clear of the trees that stand alone so those read against the sky.
  const near = createRng(23)
  for (let x = 6; x < width - 30; ) {
    const size = Math.floor(2 + near() * 5)
    for (let i = 0; i < size; i++) {
      const r = 4.5 + near() * 5.5
      const cx = Math.round(x + r)
      x += r * (1.1 + near() * 0.5)
      const blocked = FIELD_TREES.some(tree => Math.abs(cx - (middle + tree.x)) < tree.rx + r + 8)
      if (blocked || cx > width - 12) continue
      paintTree(layer, near, cx, horizon + 1, r * 1.08, r, 0, pal, wind)
    }
    x += 16 + near() * 64
  }
}

// ─────────────────────────────────────────────────────────────────────
// Field
// ─────────────────────────────────────────────────────────────────────

function paintField(layer: PixelLayer, horizon: number, pal: Palette) {
  const width = layer.width
  const depth = layer.height - horizon
  const turn = (2 * Math.PI) / width
  const [far, mid, near] = pal.grass

  // Three bands of green whose borders roll gently (whole waves across the
  // world, so the field tiles) and break into tufts instead of a clean line.
  for (let x = 0; x < width; x++) {
    const toMid = depth * 0.36 + 1.6 * Math.sin(x * turn * 5) + 1.1 * Math.sin(x * turn * 13 + 1)
    const toNear = depth * 0.68 + 1.8 * Math.sin(x * turn * 4 + 2) + 1.2 * Math.sin(x * turn * 11)
    for (let d = 0; d < depth; d++) {
      const tuft = (x * 7 + (x >> 2) * 3) % 5 === 0 ? 1 : 0
      const color = d < toMid + tuft ? far : d < toNear + tuft ? mid : near
      put(layer, x, horizon + d, color, true)
    }
  }

  // Blades: short strokes one band lighter or darker than the grass around.
  const marks = createRng(31)
  const bands = [far, mid, near, pal.blades[1]]
  for (let i = 0; i < width * depth * 0.07; i++) {
    const x = Math.floor(marks() * width)
    const y = horizon + 3 + Math.floor(marks() * (depth - 3))
    const here = bands.indexOf(get(layer, x, y, true))
    if (here < 0) continue
    const color = marks() < 0.5 ? bands[Math.max(0, here - 1)] : bands[Math.min(3, here + 1)]
    put(layer, x, y, color, true)
    if (marks() < 0.5) put(layer, x, y - 1, color, true)
  }
}

function paintForeground(
  layer: PixelLayer, horizon: number, pal: Palette, twinkles: Twinkle[], wind: Wind,
) {
  const width = layer.width
  const height = layer.height
  const depth = height - horizon
  const rng = createRng(47)
  const [dark, light] = pal.blades

  // A fringe of blades along the bottom edge. The wind bends a blade from
  // its foot: the higher up, the further it moves.
  for (let x = 0; x < width; x++) {
    const tall = 2 + Math.floor(rng() * 3) + (rng() < 0.16 ? 2 + Math.floor(rng() * 3) : 0)
    const color = rng() < 0.3 ? light : dark
    const push = wind(x) * GRASS_SWAY
    for (let d = 0; d < tall; d++) {
      const bend = Math.round((push * d * d) / (tall * tall))
      put(layer, x + bend, height - 1 - d, d === tall - 1 && tall > 4 ? light : color, true)
    }
  }
  // Taller leaning blades in clumps.
  for (let x = 0; x < width; ) {
    x += 5 + Math.floor(rng() * 22)
    const clump = 2 + Math.floor(rng() * 4)
    for (let i = 0; i < clump; i++) {
      const lean = (rng() - 0.5) * 5
      const length = 5 + rng() * Math.min(8, depth * 0.35)
      const bx = x + Math.floor(rng() * 6)
      const color = rng() < 0.35 ? light : dark
      const bend = lean + wind(bx) * GRASS_SWAY
      for (let d = 0; d < length; d++) {
        put(layer, Math.round(bx + (bend * d * d) / (length * length)), height - 1 - d, color, true)
      }
    }
  }

  // Flowers: CraftBot orange in the near grass, white specks further out.
  // A flower's head nods a pixel with the wind; its stem stays put.
  const flowers = createRng(59)
  for (let i = 0; i < width / 24; i++) {
    const x = Math.floor(flowers() * width)
    const y = height - 4 - Math.floor(flowers() * Math.max(2, depth * 0.42))
    const head = x + Math.round(wind(x) * FLOWER_SWAY)
    put(layer, x, y + 2, dark, true)
    put(layer, x, y + 3, dark, true)
    for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) put(layer, head + dx, y + dy, pal.flower, true)
    put(layer, head, y, pal.flowerCore, true)
  }
  for (let i = 0; i < width / 14; i++) {
    const x = Math.floor(flowers() * width)
    const y = horizon + 3 + Math.floor(flowers() * Math.max(1, depth * 0.6))
    put(layer, x, y, pal.daisy, true)
  }

  if (pal.night) {
    const glow = createRng(67)
    for (let i = 0; i < width / 30; i++) {
      twinkles.push({
        x: Math.floor(glow() * width),
        y: horizon - 7 + Math.floor(glow() * (depth + 2)),
        color: pal.night.firefly,
        period: 2.6 + glow() * 3.6,
        phase: glow(),
        lit: 0.38,
      })
    }
  }
}

// ─────────────────────────────────────────────────────────────────────

/** Row of the landscape strip its horizon is on. */
const horizonOf = (landRows: number) => landRows - clamp(Math.round(landRows * 0.32), 10, 24)

/** The landscape along the bottom of the panel, `landRows` art pixels
 *  tall: the field and the treeline, and the cloud banks behind them. */
export function buildLandscape(landRows: number, theme: SceneTheme): LandscapeArt {
  const pal = theme === 'dark' ? NIGHT : DAY
  const width = SCENE_WORLD_WIDTH
  const middle = width / 2
  const horizon = horizonOf(landRows)
  const twinkles: Twinkle[] = []

  // Clouds are sized for a roomy sky and shrink with a short one.
  const scale = clamp(horizon / 84, 0.55, 1.25)
  const banks = BANKS.map(spec =>
    buildCloud(
      { ...spec, x: middle + spec.x, width: spec.width * scale, height: spec.height * scale },
      horizon,
      pal.cloud,
    ),
  )

  // Every frame is painted from the same seeds, so only what the wind
  // moves differs between them. The fireflies are collected once.
  const paint = (wind: Wind, lights: Twinkle[]) => {
    const front = createLayer(width, landRows)
    paintTreeline(front, horizon, pal, wind)
    paintField(front, horizon, pal)
    FIELD_TREES.forEach((tree, i) => {
      paintTree(
        front, createRng(101 + i), middle + tree.x, horizon + tree.drop, tree.rx, tree.ry, tree.trunk, pal, wind,
      )
    })
    paintForeground(front, horizon, pal, lights, wind)
    return front
  }
  return {
    still: paint(STILL, twinkles),
    windFrames: WIND_FRAMES,
    paintWindFrame: frame => paint(windFrame(frame), []),
    banks,
    twinkles,
  }
}

/** The clouds along the top of the panel, for a sky `skyRows` thick there.
 *  Rows count from the top of the panel. */
export function buildSkyClouds(skyRows: number, theme: SceneTheme): CloudSprite[] {
  const pal = theme === 'dark' ? NIGHT : DAY
  const scale = skyRows / SKY_ROWS
  return SKY_CLOUDS.map(spec =>
    buildCloud(
      {
        ...spec,
        x: SCENE_WORLD_WIDTH / 2 + spec.x,
        lift: spec.lift * scale,
        width: spec.width * scale,
        height: spec.height * scale,
      },
      skyRows,
      pal.cloud,
    ),
  )
}

/** The sky behind everything and the clear middle cut out of it, both the
 *  size of the panel. */
export function buildSky(frame: SceneFrame, theme: SceneTheme): SkyArt {
  const pal = theme === 'dark' ? NIGHT : DAY
  const { cols, rows, skyRows, landRows } = frame
  const { depths, thickness } = skyDepths(frame)
  const twinkles: Twinkle[] = []

  const back = createLayer(cols, rows)
  paintSky(back, depths, thickness, pal.sky)
  if (pal.night) {
    const origin = Math.floor((cols - SCENE_WORLD_WIDTH) / 2)
    paintNightSky(back, origin, rows - landRows + horizonOf(landRows), skyRows, pal.night, twinkles)
  }

  return { back, clearing: buildClearing(cols, rows, depths), twinkles }
}

// The parts of the field that the Christmas scene is made of
// (christmasSceneArt).
export {
  BANKS, bayer, buildCloud, clamp, createLayer, createRng, DAY, get, GRASS_SWAY, horizonOf, mod, NIGHT, paintTreeline,
  put, STILL, WIND_FRAMES, windFrame,
}
export type { Palette, Wind }
