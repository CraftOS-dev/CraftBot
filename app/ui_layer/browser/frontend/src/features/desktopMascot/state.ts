import { useSyncExternalStore } from 'react'
import { register } from '../../store/socket/messageRegistry'
import { getSocketClient } from '../../store/socket/socketInstance'

// The mascot on the user's desktop (app/desktop_mascot.py): its settings and
// how it is. CraftBot keeps both; every window has them from `init` on.
// (Not in the Redux store: the terminal edition has the same store and no
// desktop mascot.)

export type MascotSize = 'small' | 'medium' | 'large'
/** What it says by itself; each has the ones before it too. */
export type MascotSpeaks = 'need' | 'done' | 'news'

interface DesktopMascotSettings {
  on: boolean
  size: MascotSize
  speaks: MascotSpeaks
  walks: boolean
  hideInFullScreen: boolean
  private: boolean
  /** 'Ctrl+Shift+Space'; '' for none. */
  shortcut: string
}

export interface DesktopMascotState extends DesktopMascotSettings {
  status: 'off' | 'starting' | 'on' | 'failed'
  /** Why it failed: no_screen, wayland, no_program, download, start, ended. */
  reason: string | null
  /** False when another program has the shortcut. */
  shortcutFree: boolean
  /** The last change made in this window could not be saved. */
  saveFailed?: boolean
}

let state: DesktopMascotState | null = null
/** As CraftBot said it last: `state` is ahead of it while a change is saved. */
let saved: DesktopMascotState | null = null
/** How many changes made here wait for their reply. */
let saving = 0
const listeners = new Set<() => void>()

function show(next: DesktopMascotState) {
  state = next
  listeners.forEach(listener => listener())
}

function receive(next: unknown) {
  if (!next || typeof next !== 'object') return
  saved = next as DesktopMascotState
  show(saved)
}

export const desktopMascot = () => state

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** Null until CraftBot has said how it is. */
export const useDesktopMascot = () => useSyncExternalStore(subscribe, desktopMascot)

/** Shown at once; CraftBot's answer has the last word. */
export function changeDesktopMascot(change: Partial<DesktopMascotSettings>) {
  if (state) show({ ...state, ...change, saveFailed: false })
  saving++
  getSocketClient().send('settings_update', { settings: { desktopMascot: change } })
}

register('init', data => receive((data as { desktopMascot?: unknown }).desktopMascot))
register('desktop_mascot', receive)
register('settings_update', data => {
  const { success, settings } = data as { success?: boolean; settings?: object }
  if (!saving || (success && !(settings && 'desktopMascot' in settings))) return
  saving--
  if (!success && saved) show({ ...saved, saveFailed: true })
})
