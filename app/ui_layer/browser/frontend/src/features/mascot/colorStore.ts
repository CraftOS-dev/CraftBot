import { useSyncExternalStore } from 'react'
import { readMascotColors, type MascotColors } from '@mascot/mascotColors'
import { register } from '../../store/socket/messageRegistry'
import { startColors } from './pageColors'

// The colors the user gave the CraftBot mascot. CraftBot keeps them, so every
// window and device shows the same mascot. A color just chosen shows at once,
// ahead of what is saved. (Not in the Redux store: the terminal edition has
// the same store and no mascot.)

let colors = startColors()
let saved = colors
const listeners = new Set<() => void>()

const same = (a: MascotColors, b: MascotColors) => a.body === b.body && a.accent === b.accent

function show(next: MascotColors) {
  if (same(next, colors)) return
  colors = next
  listeners.forEach(listener => listener())
}

export const mascotColors = () => colors

export function chooseMascotColors(part: Partial<MascotColors>) {
  show({ ...colors, ...part })
}

/** The choice could not be saved. */
export function dropMascotChoice() {
  show(saved)
}

/** CraftBot has these now, chosen here or in another window. A newer choice
 *  made here stays on screen: it is saved next. */
function receive(value: unknown) {
  const next = readMascotColors(value)
  const settled = same(colors, saved)
  saved = next
  if (settled) show(next)
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export const useShownMascotColors = () => useSyncExternalStore(subscribe, mascotColors)

register('init', data => receive((data as { mascotColors?: unknown }).mascotColors))

register('settings_update', data => {
  const { success, settings } = data as { success?: boolean; settings?: { mascotColors?: unknown } }
  if (success && settings && 'mascotColors' in settings) receive(settings.mascotColors)
})
