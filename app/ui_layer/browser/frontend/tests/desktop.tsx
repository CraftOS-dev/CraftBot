// The mascot's window (src/desktop) with the real store and chat input. The
// test plays both sides: CraftBot, and the program that draws the window
// (desktop/mascot). No user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import type { HostMessage, Stand } from '../src/desktop/bridge'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { setConnected } from '../src/store/slices/connectionSlice'
import { ToastProvider } from '../src/contexts/ToastContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'

const query = new URLSearchParams(location.search)
document.documentElement.setAttribute('data-theme', query.get('theme') || 'light')

// ── The program ──
const calls: [string, Record<string, unknown> | undefined][] = []
const feet = { x: Number(query.get('x') || 700), y: Number(query.get('y') || 700) }
const screen = { width: Number(query.get('width') || innerWidth), height: Number(query.get('height') || 700) }
const stand = (): Stand => ({ left: -feet.x, top: -feet.y, right: screen.width - feet.x, bottom: screen.height - feet.y})
const program = { idle: 60_000 as number | null, shortcut: true, snip: null as string | null, keyboard: false, dropAt: null as Stand | null }
Object.assign(window, { __TAURI_INTERNALS__: {
  invoke: async (command: string, args?: Record<string, unknown>) => {
    calls.push([command, args])
    if (command === 'ready') return { feet: [feet.x, feet.y], size: [innerWidth, innerHeight], away: query.has('away') }
    if (command === 'options') return { stand: stand(), shortcut: program.shortcut }
    if (command === 'idle') return program.idle
    if (command === 'snip') return program.snip
    if (command === 'keyboard') program.keyboard = !!args!.on
    if (command === 'release') { setTimeout(() => window.craftbotDesktop!({ landed: program.dropAt ?? stand() }), 10); return true }
    return null
  },
} })

// ── CraftBot ──
const requests: Record<string, any>[] = []
const handlers = new Set<(message: any) => void>()
const client = getSocketClient()
client.connect = () => {}
client.onAnyMessage = handler => { handlers.add(handler); return () => { handlers.delete(handler) } }
client.sendString = payload => { requests.push(JSON.parse(payload)) }
client.send = (type, data = {}) => { requests.push({ type, ...data }) }
client.sendNow = (type, data = {}) => { requests.push({ type, ...data }); return true }
Object.defineProperty(client, 'isConnected', { get: () => true })
const { store } = await import('../src/store')
const { MascotAgentProvider, MascotColorsOnPage } = await import('../src/features/mascot')
const { DesktopPage } = await import('../src/desktop/Desktop')
await i18n.changeLanguage(query.get('lang') || 'en')
const receive = (type: string, data: unknown) => handlers.forEach(handler => handler({ type, data }))

store.dispatch(setConnected(true))
let settings: Record<string, unknown> = { on: true, size: query.get('size') || 'medium', speaks: query.get('speaks') || 'news', walks: query.has('walks'), hideInFullScreen: true, private: false, shortcut: 'Ctrl+Shift+Space', status: 'on', reason: null, shortcutFree: true }
const configure = (change: Record<string, unknown>) => { settings = { ...settings, ...change }; receive('desktop_mascot', settings) }
const now = () => Date.now() / 1000
let count = 0
const message = (sessionId: string, style: string, content: string, more = {}) => ({ messageId: `m${++count}`, sessionId, sender: style === 'user' ? 'You' : 'Pixel', style, content, timestamp: now() + count / 1000, ...more })
const session = (id: string, title: string) => ({ id, type: id === 'main' ? 'main' : 'chat', title, createdAt: '2026-12-20', lastActiveAt: `2026-12-2${count}`, shownAppKey: null, linkedAppKeys: [] })
receive('init', { agentName: 'Pixel', mascotColors: null, desktopMascot: settings, status: '', agentState: 'idle', actions: [], busySessions: [], lastSeenMessageIds: {},
  sessions: [session('main', 'Main'), session('kyoto', 'Trip to Kyoto'), session('report', 'Weekly report'),
    // More of them, one with a very long title and one of an Agent App.
    ...Array.from({ length: Number(query.get('chats') || 0) }, (_, i) => session(`more${i}`, i ? `Chat number ${i}` : 'Asks your AI agent for the morning brief: research, the Big 3 with time slots and if-then plans, one directive per domain')),
    ...(query.has('chats') ? [{ ...session('life', 'Advance Life OS'), agentAppFrameworkKey: JSON.stringify(['framework', '/apps/life', 'life']) }] : [])],
  messages: [{ ...message('kyoto', 'agent', 'An old question?', { questions: [{ question: 'Old?', options: ['Yes'], allowFreeText: false }] }), timestamp: now() - 4 * 86400 }] })
Object.assign(window, {
  desktop: {
    calls, requests, receive, program, configure,
    host: (value: HostMessage) => window.craftbotDesktop!(value),
    say: (sessionId: string, style: string, content: string, more?: object) => { const m = message(sessionId, style, content, more); receive('chat_message', m); return m.messageId },
    busy: (sessionId: string, busy: boolean) => receive('session_busy', { sessionId, busy, state: busy ? 'running' : 'idle', waitingOn: [] }),
  },
})

createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}><MemoryRouter><ToastProvider><WebSocketProvider>
  <MascotColorsOnPage /><MascotAgentProvider><DesktopPage /></MascotAgentProvider>
</WebSocketProvider></ToastProvider></MemoryRouter></Provider></React.StrictMode>)
