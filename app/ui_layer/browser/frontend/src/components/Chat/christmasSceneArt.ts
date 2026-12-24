// Pixel art for the New Task hero of the Christmas update: the field
// (draftSceneArt) in winter. The sky, the clouds, the horizon and the round
// trees are the field's own, in the same places, with snow on the ground and
// on the trees. The tree that stands alone in the middle of the field is a
// tall Christmas tree with presents under it, the other two are small
// decorated firs, and firs stand between the round trees. Strings of lights
// hang between candy canes, and sprigs of holly grow where the field has its
// orange flowers. Snow falls, the lights twinkle, and Santa flies over in
// his sleigh, along the top of the panel.
//
// This file and ChristmasScene.tsx are all of it. The field's own files draw
// the field as before.

import {
  BANKS,
  bayer,
  buildCloud,
  clamp,
  createLayer,
  createRng,
  DAY,
  get,
  GRASS_SWAY,
  horizonOf,
  mod,
  NIGHT,
  paintTreeline,
  put,
  SCENE_WORLD_WIDTH,
  STILL,
  WIND_FRAMES,
  windFrame,
  type LandscapeArt,
  type Palette,
  type PixelLayer,
  type SceneFrame,
  type SceneTheme,
  type Twinkle,
  type Wind,
} from './draftSceneArt'

/** Each tone list runs from the shaded side to the lit side. */
interface XmasColors {
  snow: [number, number, number, number, number]
  /** The far, hazy treeline. */
  frost: number[]
  fir: [number, number, number, number]
  red: [number, number, number]
  gold: [number, number, number]
  blue: [number, number, number]
  /** The coloured lights, and the flash of one that is lit. */
  bulb: number[]
  spark: number
  glint: number
  wire: number
  /** Lamp light on the snow around a decorated tree, from its edge in. */
  glow?: [number, number, number]
  coat: [number, number, number]
  skin: [number, number]
  ink: number
}

const XMAS_DAY: XmasColors = {
  snow: [0x8fb4e2, 0xb5d0f0, 0xd7e7f9, 0xeff6fe, 0xffffff],
  frost: [0x8db4cf, 0xaecbe0, 0xe2eefa],
  fir: [0x17473a, 0x236350, 0x35835c, 0x5cab6c],
  red: [0x9c1a2c, 0xdc2f36, 0xff7060],
  gold: [0xc8861a, 0xffc62e, 0xffef9c],
  blue: [0x2a55b8, 0x4a86ea, 0x9cc6ff],
  bulb: [0xff4a3a, 0xffd23f, 0x52dc74, 0x58b8ff],
  spark: 0xfffbe0,
  glint: 0xffffff,
  wire: 0x2b5c4c,
  coat: [0x5f3a22, 0x935f38, 0xc48d58],
  skin: [0xdc9470, 0xf8c4a0],
  ink: 0x2a2030,
}

const XMAS_NIGHT: XmasColors = {
  snow: [0x202f5a, 0x2e4272, 0x40588e, 0x5a75ab, 0x90a9d8],
  frost: [0x16243f, 0x1d2f52, 0x2c4270],
  fir: [0x0b2028, 0x12303a, 0x1b444a, 0x2c6258],
  red: [0x6a1a2a, 0xb82c34, 0xff6a52],
  gold: [0x94641e, 0xeab23c, 0xffe69a],
  blue: [0x24408c, 0x3f6cc8, 0x86b0f4],
  bulb: [0xff4a3a, 0xffd23f, 0x52dc74, 0x58b8ff],
  spark: 0xfffbe0,
  glint: 0xe8eeff,
  wire: 0x0b2028,
  glow: [0x6c678e, 0xa68672, 0xdcae70],
  coat: [0x51382e, 0x80593f, 0xb08256],
  skin: [0xb07a62, 0xe0aa8a],
  ink: 0x0c0c18,
}

const tonesOf = (theme: SceneTheme): { pal: Palette; c: XmasColors } =>
  theme === 'dark' ? { pal: NIGHT, c: XMAS_NIGHT } : { pal: DAY, c: XMAS_DAY }

/** The middle column of the world. The positions below are offsets from it. */
const MIDDLE = SCENE_WORLD_WIDTH / 2

type Paper = 'red' | 'blue' | 'green' | 'gold' | 'white'

/** Where everything stands. */
const XMAS: {
  tree: number
  small: [x: number, h: number][]
  firs: [x: number, h: number][]
  canes: number[][]
  gifts: [x: number, down: number, w: number, h: number, paper: Paper, ribbon: Paper][]
} = {
  // The Christmas tree: the field's middle tree.
  tree: -64,
  // The small decorated trees, with their heights.
  small: [[-300, 36], [205, 33]],
  // Firs along the horizon: the position and the height.
  firs: [
    [-374, 25], [-357, 31], [-342, 22], [-268, 28], [-252, 21], [-204, 29], [-191, 21], [-140, 30], [4, 28], [18, 21],
    [84, 25], [122, 31], [137, 22], [230, 24], [272, 31], [286, 22], [328, 27], [342, 20],
  ],
  // The candy canes, in groups. Lights hang between the canes of a group.
  canes: [[-226, -170, -114], [-14, 44, 102, 158], [246, 302, 358]],
  // The presents: the position, how many rows in front of the tree, the
  // width, the height, and the paper and the ribbon.
  gifts: [
    [-25, 1, 10, 8, 'blue', 'white'], [-15, 2, 9, 11, 'red', 'gold'], [15, 1, 11, 9, 'green', 'red'], [25, 2, 8, 6, 'red', 'white'],
    [-20, 5, 8, 6, 'gold', 'red'], [-7, 5, 11, 7, 'green', 'gold'], [5, 6, 9, 9, 'red', 'gold'], [18, 6, 10, 6, 'blue', 'gold'],
  ],
}

/** The least columns on each side of the middle that show the Christmas tree
 *  and its presents whole. */
export const CHRISTMAS_TREE_HALF_COLS = 98

// ─────────────────────────────────────────────────────────────────────
// Shapes
// ─────────────────────────────────────────────────────────────────────

function fillRect(layer: PixelLayer, x: number, y: number, w: number, h: number, color: number) {
  for (let row = y; row < y + h; row++) {
    for (let col = x; col < x + w; col++) put(layer, col, row, color, true)
  }
}

/** A pixel that is lit for part of every period, over the color `base`. It
 *  is dropped later if something else ended up painted there. */
interface Lamp extends Twinkle {
  base: number
}

function addLamp(
  layer: PixelLayer, lamps: Lamp[], x: number, y: number, base: number, color: number, period: number, phase: number,
  lit: number,
) {
  lamps.push({ x: mod(x, layer.width), y, base, color, period, phase, lit })
}

/** A sprite from rows of text: each letter is a color of `key`, and a dot is
 *  clear. */
function spriteOf(rows: string[], key: Record<string, number>): PixelLayer {
  const art = createLayer(Math.max(...rows.map(row => row.length)), rows.length)
  rows.forEach((row, y) => {
    for (let x = 0; x < row.length; x++) {
      if (row[x] !== '.') put(art, x, y, key[row[x]], false)
    }
  })
  return art
}

/** Stamps a sprite onto a layer that wraps. */
function stampOn(layer: PixelLayer, sprite: PixelLayer, x: number, y: number) {
  for (let row = 0; row < sprite.height; row++) {
    for (let col = 0; col < sprite.width; col++) {
      const color = get(sprite, col, row, false)
      if (color >= 0) put(layer, x + col, y + row, color, true)
    }
  }
}

// ─────────────────────────────────────────────────────────────────────
// Trees
// ─────────────────────────────────────────────────────────────────────

/** One layer of a fir's boughs, in rows above the foot of the tree. */
interface Tier {
  up: number
  top: number
  half: number
}

/** A fir: layers of boughs that hang at their tips, each in the shadow of
 *  the one above. `h` is its height, `half` half its width and `cover` how
 *  much snow lies on it, from 0 to 1. Returns its layers, from the lowest
 *  up. */
function paintFir(
  layer: PixelLayer, rng: () => number, x: number, foot: number, h: number, half: number, cover: number, c: XmasColors,
  pal: Palette,
): Tier[] {
  const large = h >= 40
  const stem = Math.max(2, Math.round(h * 0.1))
  const wide = large ? 2 : 1
  for (let dx = -Math.round(half * 0.95); dx <= Math.round(half * 0.95); dx++) {
    put(layer, x + dx, foot, c.snow[1], true)
    if (Math.abs(dx) < half * 0.62) put(layer, x + dx, foot + 1, c.snow[1], true)
  }
  for (let up = 0; up <= stem + 2; up++) {
    for (let dx = -wide; dx < wide; dx++) put(layer, x + dx, foot - up, dx < 0 ? pal.trunk[0] : pal.trunk[1], true)
  }
  const crownRows = h - stem
  const count = clamp(Math.round(h / 8), 3, 7)
  const tiers: Tier[] = []
  for (let i = 0; i < count; i++) {
    const up = stem + crownRows * (i / count)
    const top = i === count - 1 ? h : Math.min(h, up + (crownRows / count) * 1.9)
    const reach = Math.max(1.8, half * Math.pow(1 - i / (count + 0.3), 0.92))
    tiers.push({ up, top, half: reach })
    const edge = Math.round(reach)
    for (let dx = -edge; dx <= edge; dx++) {
      const a = Math.min(1, Math.abs(dx) / reach)
      const v = dx / reach
      const roll = rng()
      // The boughs hang: their tips are lower than the middle, and every
      // third column a tip hangs one row further.
      const low = Math.round(up - a * a * (large ? 2.6 : 1.6)) - (mod(dx + i, 3) === 0 ? 1 : 0)
      const high = Math.round(up + (top - up) * Math.pow(1 - a, 0.9))
      // The shadow of these boughs on the ones below.
      if (i > 0) {
        for (let k = low - (large && v < 0.3 ? 2 : 1); k < low; k++) {
          if (c.fir.includes(get(layer, x + dx, foot - k, true))) put(layer, x + dx, foot - k, c.fir[0], true)
        }
      }
      // Snow lies along the boughs, from their tips inward.
      const inward = 1.02 - cover * 0.98
      const snowy = a > inward && roll < 0.55 + cover * 0.42 ? (cover > 0.7 && a > 0.4 ? 2 : 1) : 0
      const snowTop = low + (large ? 1 : 0) + snowy
      for (let k = low; k <= Math.max(high, low + 1); k++) {
        let tone = v < -0.62 ? 0 : v < -0.12 ? 1 : v < 0.5 ? 2 : 3
        // Needles: short strokes that follow the boughs outward.
        const stroke = mod(k * 2 + Math.abs(dx) + i * 3, 6)
        if (stroke === 0) tone = Math.max(0, tone - 1)
        else if (stroke === 3) tone = Math.min(3, tone + 1)
        if (k === low) tone = Math.max(0, tone - 1)
        let color = c.fir[tone]
        if (k > snowTop - snowy && k <= snowTop) {
          const crest = k === snowTop
          color = c.snow[v < -0.25 ? (crest ? 3 : 1) : crest ? 4 : 2]
        }
        put(layer, x + dx, foot - k, color, true)
      }
    }
  }
  return tiers
}

/** The star on top of a tree. */
const STARS = {
  large: ['....Y....', '....Y....', '...YYG...', 'YYYYYGGGG', '.GYYYGGG.', '..GYGGG..', '..GGGGg..', '.GGg.gGg.', '.Gg...gg.'],
  small: ['..Y..', '..Y..', 'YYYGG', '.GYG.', '.G.g.'],
}

/** Hangs garlands, balls and lights on a fir, and puts a star on it. */
function dressFir(
  layer: PixelLayer, x: number, foot: number, h: number, tiers: Tier[], seed: number, c: XmasColors, lamps: Lamp[],
) {
  const rng = createRng(seed)
  const large = h >= 40
  const onTree = (px: number, py: number) => {
    const color = get(layer, px, py, true)
    return c.fir.includes(color) || c.snow.includes(color)
  }
  const colors = [c.red, c.gold, c.blue]
  tiers.forEach((tier, i) => {
    const reach = tier.half
    const visible = (tier.top - tier.up) / 2.1
    // The garland hangs in a bow from one side to the other, higher on
    // alternate sides.
    if (i < tiers.length - 1) {
      for (let dx = -Math.ceil(reach); dx <= reach; dx++) {
        const a = dx / reach
        const up = tier.up + visible * 0.92 - (large ? 3.4 : 2) * (1 - a * a) + (mod(i, 2) === 0 ? 1 : -1) * a * (large ? 1.6 : 0.8)
        const y = foot - Math.round(up)
        if (!onTree(x + dx, y)) continue
        const link = mod(dx + 40, 4)
        put(layer, x + dx, y, c.gold[[1, 2, 1, 0][link]], true)
        if (large && link === 1 && onTree(x + dx, y + 1)) put(layer, x + dx, y + 1, c.gold[0], true)
      }
    }
    // Balls along the lower edge of the boughs.
    const step = large ? 7 : 5
    const n = Math.max(1, Math.round((2 * reach - 2) / step))
    for (let k = 0; k < n; k++) {
      const dx = Math.round(((k + 0.5) / n - 0.5) * (2 * reach - 2))
      const y = foot - Math.round(tier.up + 1 - Math.pow(dx / reach, 2) * 1.4)
      const [shade, body, lit] = colors[mod(k + i * 2, 3)]
      if (large && reach > 4) {
        fillRect(layer, x + dx - 1, y - 1, 3, 3, body)
        put(layer, x + dx - 1, y + 1, shade, true)
        put(layer, x + dx - 1, y, shade, true)
        put(layer, x + dx + 1, y - 1, lit, true)
      } else {
        fillRect(layer, x + dx, y - 1, 2, 2, body)
        put(layer, x + dx, y, shade, true)
        put(layer, x + dx + 1, y - 1, lit, true)
      }
    }
  })
  // Small lights between them, each with a rhythm of its own.
  for (let i = 0; i < h * (large ? 1.5 : 0.9); i++) {
    const tier = tiers[Math.floor(rng() * tiers.length)]
    const px = x + Math.round((rng() * 2 - 1) * tier.half * 0.86)
    const py = foot - Math.round(tier.up + rng() * (tier.top - tier.up) * 0.5)
    const color = c.bulb[Math.floor(rng() * c.bulb.length)]
    const period = 1.6 + rng() * 2.6
    const phase = rng()
    const clear = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]].every(([dx, dy]) => c.fir.includes(get(layer, px + dx, py + dy, true)))
    if (!clear) continue
    put(layer, px, py, color, true)
    addLamp(layer, lamps, px, py, color, c.spark, period, phase, 0.45)
  }
  const star = spriteOf(STARS[large ? 'large' : 'small'], { Y: c.gold[2], G: c.gold[1], g: c.gold[0] })
  stampOn(layer, star, x - Math.floor(star.width / 2), foot - h - star.height + (large ? 3 : 2))
}

// ─────────────────────────────────────────────────────────────────────
// Decoration
// ─────────────────────────────────────────────────────────────────────

/** A present with a ribbon and a bow. `x` is its left edge. */
function paintGift(
  layer: PixelLayer, x: number, foot: number, w: number, h: number, paper: Paper, ribbon: Paper, c: XmasColors,
) {
  const papers: Record<Paper, number[]> = {
    red: c.red, blue: c.blue, green: c.fir.slice(1), gold: c.gold, white: [c.snow[1], c.snow[3], c.snow[4]],
  }
  const [shade, body, lit] = papers[paper]
  const [dark, band, light] = papers[ribbon]
  const middle = x + Math.floor(w / 2)
  fillRect(layer, x, foot - h + 1, w, h, body)
  fillRect(layer, x, foot - h + 1, 1, h, shade)
  fillRect(layer, x, foot, w, 1, shade)
  // The lid is one pixel wider to both sides.
  fillRect(layer, x - 1, foot - h, w + 2, 2, lit)
  fillRect(layer, x - 1, foot - h + 1, w + 2, 1, body)
  put(layer, x - 1, foot - h + 1, shade, true)
  fillRect(layer, x, foot - h + 2, w, 1, shade)
  // The ribbon and its bow.
  fillRect(layer, middle - 1, foot - h, 2, h + 1, band)
  fillRect(layer, middle - 1, foot - h + 2, 1, h - 1, dark)
  fillRect(layer, middle - 3, foot - h - 2, 2, 2, band)
  fillRect(layer, middle + 1, foot - h - 2, 2, 2, light)
  put(layer, middle - 3, foot - h - 1, dark, true)
  put(layer, middle + 2, foot - h - 1, dark, true)
  fillRect(layer, middle - 1, foot - h - 1, 2, 1, dark)
}

/** The bow of a candy cane: column, row and tone of gold. */
const CANE_BOW = [
  [-2, -1, 1], [-1, -1, 2], [3, -1, 2], [4, -1, 1], [-2, 0, 1], [-1, 0, 1], [0, 0, 1], [1, 0, 0], [2, 0, 1], [3, 0, 1], [4, 0, 1],
  [-1, 1, 0], [3, 1, 0], [-2, 2, 0], [4, 2, 0],
]

/** A candy cane of `h` rows with a bow. `x` is the left column of its stem,
 *  which is three pixels wide, and its hook opens to the right. */
function paintCane(layer: PixelLayer, x: number, foot: number, h: number, c: XmasColors) {
  for (let dx = -2; dx <= 5; dx++) put(layer, x + dx, foot + 1, c.snow[1], true)
  // Stripes that climb to the right, three rows of each color. `side` is 0
  // on the shaded edge, 1 in the middle and 2 on the lit edge.
  const paint = (px: number, py: number, along: number, side: number) =>
    put(layer, px, py, mod(along, 6) < 3 ? c.red[side === 0 ? 0 : 1] : c.snow[[1, 4, 2][side]], true)
  const bend = h - 5
  for (let up = 0; up < bend; up++) {
    for (let dx = 0; dx < 3; dx++) paint(x + dx, foot - up, up + dx, dx)
  }
  // The hook: half a ring around a point right of the stem, then down.
  const cx = x + 4.5
  const cy = foot - bend + 0.5
  for (let py = Math.floor(cy - 5); py < cy; py++) {
    for (let px = x; px < x + 9; px++) {
      const away = Math.hypot(px + 0.5 - cx, py + 0.5 - cy)
      if (away > 4.6 || away < 1.5) continue
      const turn = Math.atan2(cy - py - 0.5, cx - px - 0.5)
      paint(px, py, bend + Math.round(turn * 3.4), away > 3.6 && turn < 1.2 ? 0 : away < 2.4 ? 2 : 1)
    }
  }
  for (let down = 0; down < 2; down++) {
    for (let dx = 6; dx < 9; dx++) paint(x + dx, Math.round(cy) + down, bend + 11 + down, dx === 6 ? 0 : 1)
  }
  const bowRow = foot - Math.round(h * 0.42)
  for (const [dx, dy, tone] of CANE_BOW) put(layer, x + dx, bowRow + dy, c.gold[tone], true)
}

/** A string of colored lights that hangs from one point to another on the
 *  row `y`, four rows lower in the middle. */
function paintLightString(
  layer: PixelLayer, x0: number, x1: number, y: number, seed: number, c: XmasColors, lamps: Lamp[],
) {
  const rng = createRng(seed)
  const hang = (x: number) => {
    const u = (x - x0) / (x1 - x0)
    return Math.round(y + 16 * u * (1 - u))
  }
  for (let x = x0; x <= x1; x++) {
    const row = hang(x)
    for (let k = Math.min(row, x > x0 ? hang(x - 1) + 1 : row); k <= row; k++) put(layer, x, k, c.wire, true)
  }
  const first = Math.floor(rng() * c.bulb.length)
  const count = Math.round((x1 - x0) / 7) - 1
  for (let i = 1; i <= count; i++) {
    const x = x0 + Math.round((i * (x1 - x0)) / (count + 1))
    const row = hang(x) + 1
    const color = c.bulb[mod(first + i - 1, c.bulb.length)]
    const period = 1.8 + rng() * 1.6
    const phase = rng()
    put(layer, x, row, c.wire, true)
    fillRect(layer, x, row + 1, 2, 2, color)
    addLamp(layer, lamps, x, row + 1, color, c.spark, period, phase, 0.45)
    addLamp(layer, lamps, x + 1, row + 1, color, c.spark, period, phase, 0.45)
  }
}

// ─────────────────────────────────────────────────────────────────────
// The field under snow
// ─────────────────────────────────────────────────────────────────────

/** Snow on the ground: white at the horizon, a little deeper toward the
 *  viewer, in soft drifts lit from the right. */
function paintSnowField(layer: PixelLayer, horizon: number, c: XmasColors) {
  const width = layer.width
  const depth = layer.height - horizon
  const turn = (2 * Math.PI) / width
  for (let x = 0; x < width; x++) {
    for (let d = 0; d < depth; d++) {
      const share = d / depth
      const drift =
        0.62 * Math.sin(x * turn * 6 + d * 0.3 + 1) + 0.45 * Math.sin(x * turn * 14 - d * 0.42 + 2) +
        0.3 * Math.sin(x * turn * 27 + d * 0.7)
      const tone = 4.3 - 1.9 * share + drift * (0.25 + 0.85 * share)
      put(layer, x, horizon + d, c.snow[clamp(Math.floor(tone + (bayer(x, d) - 0.5) * 0.7), 1, 4)], true)
    }
  }
}

/** Snow on the round trees: a cap that follows the outline of the crowns,
 *  and patches further down their lit side. */
function coverWithSnow(layer: PixelLayer, horizon: number, c: XmasColors, pal: Palette) {
  const leaf = (x: number, y: number) => pal.trees.includes(get(layer, x, y, true))
  const rng = createRng(1097)
  const turn = (2 * Math.PI) / layer.width
  for (let x = 0; x < layer.width; x++) {
    const roll = rng()
    let y = 0
    while (y < horizon && !leaf(x, y)) y++
    if (y >= horizon - 2) continue
    const deep = clamp(Math.round(2.6 + 1.1 * Math.sin(x * turn * 61) + 0.9 * Math.sin(x * turn * 97 + 1) + (roll - 0.5)), 1, 4)
    for (let k = 0; k < deep && leaf(x, y + k); k++) put(layer, x, y + k, c.snow[k === deep - 1 && deep > 1 ? 2 : 4], true)
  }
  for (let i = 0; i < layer.width / 7; i++) {
    const x = Math.floor(rng() * layer.width)
    const y = horizon - 3 - Math.floor(rng() * 11)
    const wide = 3 + Math.floor(rng() * 3)
    if (![0, wide - 1].every(dx => leaf(x + dx, y - 1) && leaf(x + dx, y + 1))) continue
    for (let dx = 0; dx < wide; dx++) {
      const end = dx === 0 || dx === wide - 1
      if (!end) put(layer, x + dx, y, c.snow[4], true)
      put(layer, x + dx, y + 1, c.snow[end ? 4 : 2], true)
    }
  }
}

/** At night the lights of a tree color the snow around its foot. */
function paintGlow(layer: PixelLayer, x: number, foot: number, reach: number, rows: number, c: XmasColors) {
  if (!c.glow) return
  for (let dy = -rows; dy <= rows; dy++) {
    for (let dx = -reach; dx <= reach; dx++) {
      if (!c.snow.includes(get(layer, x + dx, foot + dy, true))) continue
      const near = 1 - Math.hypot(dx / reach, dy / rows)
      if (near <= 0) continue
      const level = near * 3.2 + (bayer(x + dx, foot + dy) - 0.5) * 1.1
      if (level > 0.5) put(layer, x + dx, foot + dy, c.glow[clamp(Math.floor(level - 0.5), 0, 2)], true)
    }
  }
}

const HOLLY = ['..F.RL.F..', '.FFfRRfFF.', 'F.f.rR.f.F', '...f..f...']

/** Along the bottom edge: tufts of grass through the snow, holly where the
 *  field has its flowers, and glints on the snow. */
function paintForeground(layer: PixelLayer, horizon: number, c: XmasColors, pal: Palette, wind: Wind, lamps: Lamp[]) {
  const width = layer.width
  const height = layer.height
  const depth = height - horizon
  const [dark, light] = pal.blades
  /** Columns from the Christmas tree. Nothing grows through its presents. */
  const fromTree = (x: number) => Math.abs(x - MIDDLE - XMAS.tree)

  const holly = spriteOf(HOLLY, { F: c.fir[3], f: c.fir[1], R: c.red[1], L: c.red[2], r: c.red[0] })
  const flowers = createRng(59)
  const sprigs: number[] = []
  for (let i = 0; i < width / 24; i++) {
    const x = Math.floor(flowers() * width)
    const y = height - 4 - Math.floor(flowers() * Math.max(2, depth * 0.42))
    if (sprigs.some(other => Math.abs(other - x) < 15) || fromTree(x) < 36) continue
    sprigs.push(x)
    stampOn(layer, holly, x - 5, y)
  }

  const rng = createRng(1187)
  for (let x = 0; x < width; ) {
    x += 11 + Math.floor(rng() * 28)
    const blades = 3 + Math.floor(rng() * 4)
    const clear = fromTree(x + 3) > 34 &&
      !sprigs.some(sprig => Math.abs(mod(sprig - x - 3 + MIDDLE, width) - MIDDLE) < 12)
    for (let i = 0; i < blades; i++) {
      const lean = (rng() - 0.5) * 5
      const length = 3 + rng() * Math.min(6, depth * 0.32)
      const bx = x + Math.floor(rng() * 7)
      const color = rng() < 0.4 ? light : dark
      const bend = lean + wind(bx) * GRASS_SWAY
      for (let d = 0; clear && d < length; d++) {
        put(layer, Math.round(bx + (bend * d * d) / (length * length)), height - 1 - d, color, true)
      }
    }
  }

  for (let i = 0; i < width / 12; i++) {
    const x = Math.floor(rng() * width)
    const y = horizon + 2 + Math.floor(rng() * (depth - 4))
    const period = 2.4 + rng() * 3
    const phase = rng()
    const base = get(layer, x, y, true)
    if (base === c.snow[1] || base === c.snow[2] || base === c.snow[3]) {
      addLamp(layer, lamps, x, y, base, c.glint, period, phase, 0.3)
    }
  }
}

/** The snowy landscape along the bottom of the panel, as buildLandscape
 *  makes the field: a strip `landRows` tall, plus `rise` rows above it that
 *  the Christmas tree stands up into. */
export function buildChristmasLandscape(landRows: number, rise: number, theme: SceneTheme): LandscapeArt {
  const { pal, c } = tonesOf(theme)
  const sky = horizonOf(landRows)
  const horizon = rise + sky
  const depth = landRows - sky
  const at = (offset: number) => MIDDLE + offset
  // Everything is drawn for a tall panel and is smaller on a short one.
  const size = clamp((horizon - 1) / 56, 0.62, 1)
  const treeRows = clamp(Math.round((horizon - 1) * 0.86), 16, 60)

  // The field's own cloud banks, at the size they have there.
  const scale = clamp(sky / 84, 0.55, 1.25)
  const banks = BANKS.map(spec =>
    buildCloud({ ...spec, x: at(spec.x), width: spec.width * scale, height: spec.height * scale }, horizon, pal.cloud),
  )

  const paint = (wind: Wind, lamps: Lamp[]) => {
    const front = createLayer(SCENE_WORLD_WIDTH, rise + landRows)
    paintTreeline(front, horizon, { ...pal, farTrees: c.frost }, wind)
    coverWithSnow(front, horizon, c, pal)
    paintSnowField(front, horizon, c)
    const grow = createRng(1103)
    for (const [x, h] of XMAS.firs) paintFir(front, grow, at(x), horizon + 1, Math.round(h * size), h * size * 0.32, 0.95, c, pal)

    // Lights between the candy canes.
    const cane = Math.round(20 * Math.max(0.8, size))
    XMAS.canes.forEach((group, g) => {
      for (let i = 1; i < group.length; i++) {
        paintLightString(front, at(group[i - 1]) + 5, at(group[i]) + 4, horizon + 5 - cane, 1117 + g * 7 + i, c, lamps)
      }
      for (const x of group) paintCane(front, at(x), horizon + 4, cane, c)
    })

    XMAS.small.forEach(([x, h], i) => {
      const tall = Math.round(h * size)
      paintGlow(front, at(x), horizon + 4, 18, 5, c)
      const tiers = paintFir(front, createRng(1151 + i), at(x), horizon + 3, tall, tall * 0.33, 0.55, c, pal)
      dressFir(front, at(x), horizon + 3, tall, tiers, 1163 + i, c, lamps)
    })

    // The Christmas tree and the presents. Under a small tree there is room
    // for half of them.
    const foot = horizon + 4
    paintGlow(front, at(XMAS.tree), foot + 2, 52, Math.round(depth * 0.62), c)
    const tiers = paintFir(front, createRng(1171), at(XMAS.tree), foot, treeRows, treeRows * 0.34, 0.4, c, pal)
    dressFir(front, at(XMAS.tree), foot, treeRows, tiers, 1181, c, lamps)
    const spread = clamp(treeRows / 56, 0.62, 1)
    for (const [x, down, w, h, paper, ribbon] of XMAS.gifts.filter((_, i) => treeRows >= 36 || i % 3 === 1 || i === 6)) {
      const wide = Math.max(6, Math.round(w * spread))
      const left = at(XMAS.tree) + Math.round(x * spread) - Math.floor(wide / 2)
      fillRect(front, left - 2, foot + down + 1, wide + 3, 1, c.snow[0])
      paintGift(front, left, foot + down, wide, Math.max(5, Math.round(h * spread)), paper, ribbon, c)
    }

    paintForeground(front, horizon, c, pal, wind, lamps)
    return front
  }

  // A light shows only where it was not painted over, and not at the edge of
  // a crown that sways over it.
  const lamps: Lamp[] = []
  const still = paint(STILL, lamps)
  const twinkles = lamps.filter(lamp =>
    get(still, lamp.x, lamp.y, true) === lamp.base &&
    [-1, 1].every(dx => !pal.trees.includes(get(still, lamp.x + dx, lamp.y, true))),
  )
  return {
    still,
    windFrames: WIND_FRAMES,
    paintWindFrame: frame => paint(windFrame(frame), []),
    banks,
    twinkles,
  }
}

// ─────────────────────────────────────────────────────────────────────
// In the air
// ─────────────────────────────────────────────────────────────────────

/** Santa in his sleigh, with a sack of presents behind him. */
const SLEIGH = [
  '..............RR............',
  '.............RRRR...........',
  '............RRRRRL..........',
  '....bb.g...WWRRRRR..........',
  '...bBBgYg..WwWWWWWW.........',
  '...bbtttgt...sSSkS..........',
  '....tTTUUt..WWSSSSs.........',
  '...tTTUUUTt.WWWWWW..........',
  '...tTTTUUTtrRWWWWWR.........',
  'GG.tTTTTTTtrRRWWWRRRRWkk....',
  '.GGtTTTTTTtrRRRWRRRRRWk.....',
  '.gRGGGGGGGGGGGGGGGGGG...GG..',
  '..rRRRRRRRRRRRRRRRRRLG.G..G.',
  '..rRRRYRRRRRYRRRRRYRRLG...G.',
  '...rRYYYRRRYYYRRRYYYRRR..GG.',
  '...rrRYRRRRRYRRRRRYRRRRRRG..',
  '....rrrRRRRRRRRRRRRRRRRRR...',
  '......g...g......g...g......',
  'Y....g....g......g....g...G.',
  '.GGGGGGGGGGGGGGGGGGGGGGGGG..',
]
/** His free arm at two moments of a wave: rows 4 to 9, columns 19 to 23. */
const SLEIGH_WAVES = [
  ['..kk.', '..kk.', '.WW..', '.RR..', 'RRR..', 'RRkkk'],
  ['...kk', '...kk', '..WW.', '.RR..', 'RRR..', 'RRkkk'],
]

/** The sleigh with one arm of Santa's raised. */
const waving = (arm: string[]) => SLEIGH.map((row, y) => {
  const sleeve = arm[y - 4]
  if (!sleeve) return row
  return row.slice(0, 19) + [...sleeve].map((letter, i) => (letter === '.' ? row[19 + i] : letter)).join('') + row.slice(24)
})

/** A reindeer in full flight: its body, and its legs at four moments of a
 *  stride. */
const DEER_BODY = [
  '...........a..a...',
  '.........a.a.aa...',
  '.........aaa.a....',
  '..........aaaa....',
  '..........UTTT....',
  '..........TTkTT...',
  '.........TTTTTTn..',
  'WU......RTTT.tt...',
  '.UUUUUUUURTT......',
  '.TTTTTTTTRTT......',
  '.TTTTTTTTYT.......',
  '.tTTttttTTT.......',
]
const DEER_LEGS = [
  ['tTt.....TTTt......', 'tt.........ttt....', 'k.............kk..'],
  ['.tTt....TTt.......', '.t.t.....t.tt.....', 'k..k.....k...k....'],
  ['.tTt....TTt.......', '...tt...tt........', '....kk.kk.........'],
  ['.tTt....TTt.......', '.t..t....t.t......', 'k...k....k..k.....'],
]

/** Where the reindeer run, as columns from the back of the sleigh, and how
 *  long the whole team is. The one in front has the red nose. */
const TEAM = { deer: [35, 54, 73, 92], length: 110 }

/** Santa's speed in art pixels per second, and how many seconds he is away
 *  between two flights. */
const FLIGHT_SPEED = 24
const FLIGHT_PAUSE = 4
/** Art pixels between two rises of his line of flight. */
const FLIGHT_WAVE = 200
/** How far back his trail of sparks reaches. */
const TRAIL = 56

/** Panels hold one falling flake for this many art pixels. */
const FLAKE_ROOM = 620

/** A number from 0 to 1 that belongs to two whole numbers. */
function chance(a: number, b: number): number {
  let t = Math.imul(a ^ 0x9e3779b9, 0x85ebca6b) ^ Math.imul(b + 0x7f4a7c15, 0xc2b2ae35)
  t = Math.imul(t ^ (t >>> 15), 0x2c1b3c6d)
  return ((t ^ (t >>> 13)) >>> 0) / 4294967296
}

/** One pixel of the panel. */
export interface Dot {
  x: number
  y: number
  color: number
}

/** What moves in the air, in columns and rows of the panel (not of the
 *  world: there is one Santa, however wide the panel). */
export interface AirArt {
  /** Santa and his team at a moment, from back to front: the rein, the
   *  reindeer and the sleigh, then the sparks behind them. */
  team: (seconds: number) => { rein: Dot[]; sprites: { art: PixelLayer; x: number; y: number }[]; sparks: Dot[] }
  /** The falling snow. */
  flakes: (seconds: number) => Dot[]
}

/** Santa's flight along the top of the panel, and the snow. `back` is the
 *  sky of buildSky: a white flake would not show on its palest tone. */
export function buildAir(frame: SceneFrame, theme: SceneTheme, back: PixelLayer): AirArt {
  const { cols, rows, skyRows } = frame
  const { pal, c } = tonesOf(theme)
  const white = pal.night ? pal.night.stars[0] : c.snow[4]

  const key: Record<string, number> = {
    r: c.red[0], R: c.red[1], L: c.red[2], g: c.gold[0], G: c.gold[1], Y: c.gold[2], w: c.snow[2], W: white,
    s: c.skin[0], S: c.skin[1], k: c.ink, t: c.coat[0], T: c.coat[1], U: c.coat[2], a: c.coat[pal.night ? 1 : 0],
    b: c.blue[1], B: c.blue[2],
  }
  const strides = (nose: number) => DEER_LEGS.map(legs => spriteOf([...DEER_BODY, ...legs], { ...key, n: nose }))
  const deer = strides(c.ink)
  const leader = strides(c.red[pal.night ? 2 : 1])
  const sleigh = spriteOf(SLEIGH, key)
  const waves = SLEIGH_WAVES.map(arm => spriteOf(waving(arm), key))

  // Santa crosses the panel from left to right. At the start he is in the
  // middle, a little to the right. His line rises and falls slowly, and all
  // of the team follow it.
  const start = Math.round(cols / 2) - 22
  const lap = cols + TEAM.length + FLIGHT_PAUSE * FLIGHT_SPEED
  const middle = clamp(Math.round(skyRows * 0.42), 12, 21)
  const swing = clamp((skyRows - 24) * 0.2, 1.5, 4.5)
  const flightAt = (x: number) => middle + swing * Math.sin((2 * Math.PI * (x - start - 20)) / FLIGHT_WAVE)

  const team: AirArt['team'] = seconds => {
    const tick = Math.floor(seconds * 10)
    const left = mod(start + TEAM.length + Math.floor(seconds * FLIGHT_SPEED), lap) - TEAM.length
    const level = (x: number) => Math.round(flightAt(left + x))

    const rein: Dot[] = []
    for (let x = 22; x < TEAM.deer[TEAM.deer.length - 1] + 8; x++) rein.push({ x: left + x, y: level(x), color: c.red[0] })
    const sprites = TEAM.deer.map((x, i) => {
      const art = (i === TEAM.deer.length - 1 ? leader : deer)[mod(Math.floor(tick / 2) + i, DEER_LEGS.length)]
      return { art, x: left + x, y: level(x + 8) - 8 }
    })
    // He waves for the last seconds of every nine.
    const pose = mod(seconds, 9) > 6.5 ? waves[mod(Math.floor(seconds * 4), 2)] : sleigh
    sprites.push({ art: pose, x: left, y: level(14) - 9 })

    // Sparks stay behind on the line of the flight, sink and go out.
    const sparks: Dot[] = []
    for (let spot = Math.floor((left - 1) / 2) * 2; spot > left - TRAIL; spot -= 2) {
      const age = (left - spot) / TRAIL
      if (chance(spot, tick >> 1) < age * 0.9 + 0.12) continue
      const y = Math.round(flightAt(spot) + 8 + (chance(spot, 7) - 0.5) * (5 + 6 * age) + 5 * age)
      const color = c.gold[age < 0.3 ? 2 : age < 0.7 ? 1 : 0]
      if (chance(spot, 11) < 0.2 && age < 0.5) {
        // A larger one, in the shape of a cross.
        for (const [dx, dy] of [[1, 0], [0, 1], [2, 1], [1, 2]]) sparks.push({ x: spot + dx, y: y + dy, color })
        sparks.push({ x: spot + 1, y: y + 1, color: c.gold[2] })
      } else {
        sparks.push({ x: spot, y, color })
      }
    }
    return { rein, sprites, sparks }
  }

  const rng = createRng(1201)
  const snow = Array.from({ length: Math.round((cols * rows) / FLAKE_ROOM) }, () => ({
    x: rng() * cols,
    y: rng() * (rows + 4),
    near: rng() < 0.4,
    sway: 1 + rng() * 2.5,
    period: 4 + rng() * 5,
    phase: rng() * 6.3,
    pace: rng(),
  }))
  const flakes: AirArt['flakes'] = seconds => snow.map(({ x, y, near, sway, period, phase, pace }) => {
    const drift = seconds * (near ? 2.4 : 1.2) + sway * Math.sin((2 * Math.PI * seconds) / period + phase)
    const fall = seconds * (near ? 9 + 4 * pace : 5 + 3 * pace)
    const col = mod(Math.floor(x + drift), cols)
    const row = mod(Math.floor(y + fall), rows + 4) - 2
    const onPale = !pal.night && get(back, col, row, false) === pal.sky[0]
    return { x: col, y: row, color: onPale ? pal.sky[1] : near ? white : c.snow[3] }
  })

  return { team, flakes }
}
