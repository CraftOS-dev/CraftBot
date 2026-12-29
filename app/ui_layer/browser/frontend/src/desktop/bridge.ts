// The program that draws the mascot's window (desktop/mascot). This page
// tells it which parts of the window are drawn, so clicks beside them reach
// the desktop, and hears from it what a web page cannot know: where the
// cursor is, how the screen is, and when the user stopped typing.

/** The free part of the screen around the mascot's feet, in page pixels. */
export interface Stand { left: number; top: number; right: number; bottom: number }
export interface Cursor { x: number; y: number; /** Over something drawn. */ inside: boolean }
export interface Speed { x: number; y: number }
export interface Shape { x: number; y: number; width: number; height: number }

export interface HostMessage {
  cursor?: Cursor | null
  stand?: Stand
  /** While it is dragged: how fast, in page pixels a second. */
  moved?: Speed
  /** It was let go, and is at its place. */
  landed?: Stand | null
  /** The user is in full screen: the window is away. */
  away?: boolean
  /** The shortcut was pressed. */
  ask?: boolean
}

interface HostOptions { size: number; hideInFullScreen: boolean; private: boolean; shortcut: string }

interface Internals { invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> }
declare global {
  interface Window {
    __TAURI_INTERNALS__?: Internals
    craftbotDesktop?: (message: HostMessage) => void
  }
}

const call = <T,>(command: string, args?: Record<string, unknown>): Promise<T> =>
  window.__TAURI_INTERNALS__?.invoke<T>(command, args) ?? Promise.reject(new Error('Not in the mascot\'s window.'))
const tell = (command: string, args?: Record<string, unknown>) => { call(command, args).catch(() => { /* the window is closing */ }) }

export const host = {
  /** The page runs: it is not loaded again, however long CraftBot takes to
   *  answer it. */
  loaded: () => tell('loaded'),
  /** The point between the mascot's feet, the window's size, and whether the
   *  user is in full screen, with the window away. */
  ready: () => call<{ feet: [number, number]; size: [number, number]; away?: boolean }>('ready'),
  options: (options: HostOptions) => call<{ stand: Stand | null; shortcut: boolean }>('options', { options }),
  shapes: (shapes: Shape[]) => tell('shapes', { shapes }),
  /** Follow the cursor. `hold`: the point of the mascot that comes under it,
   *  from between its feet. */
  grab: (hold: { x: number; y: number }) => tell('grab', { hold: [hold.x, hold.y] }),
  /** Let it go; true: `landed` follows. */
  release: () => call<boolean>('release').catch(() => false),
  /** Take the keyboard for a text box, or give it back. */
  keyboard: (on: boolean) => tell('keyboard', { on }),
  /** Milliseconds since the user touched keyboard or mouse; null: not known. */
  idle: () => call<number | null>('idle').catch(() => null),
  /** A part of the screen the user marks, as a base64 PNG. */
  snip: () => call<string | null>('snip').catch(() => null),
  leave: () => tell('leave'),
}

const listeners = new Set<(message: HostMessage) => void>()
window.craftbotDesktop = message => listeners.forEach(listener => listener(message))

export function onHost(listener: (message: HostMessage) => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
