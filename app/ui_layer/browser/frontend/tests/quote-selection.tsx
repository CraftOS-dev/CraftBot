// Real chat, store and message UI with a deterministic offline transport: a
// history of user and agent messages to select and quote from. Sent payloads
// are kept in window.fixtureRequests.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import type { RawMessageHandler, SocketEnvelope, TypedMessageHandler } from '../src/store/socket/types'
import { ToastProvider } from '../src/contexts/ToastContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'

const requests: Record<string, unknown>[] = []
const raw = new Set<RawMessageHandler>()
const typed = new Map<string, Set<TypedMessageHandler>>()
const client = getSocketClient()
client.connect = () => {}
client.sendString = payload => { requests.push(JSON.parse(payload)) }
client.send = (type, data = {}) => { requests.push({ type, ...data }) }
client.onAnyMessage = callback => { raw.add(callback); return () => { raw.delete(callback) } }
client.onMessage = (type, callback) => {
  if (!typed.has(type)) typed.set(type, new Set())
  typed.get(type)!.add(callback)
  return () => { typed.get(type)?.delete(callback) }
}
Object.defineProperty(client, 'isConnected', { get: () => true })
const { store } = await import('../src/store')
const { Chat } = await import('../src/components/Chat/Chat')
const { dispatchInbound } = await import('../src/store/socket/messageRegistry')
const receive = (envelope: SocketEnvelope) => {
  raw.forEach(callback => callback(envelope))
  typed.get(envelope.type)?.forEach(callback => callback(envelope.data))
}
await i18n.changeLanguage('en')
store.dispatch(setConnected(true))

const S = 'dest'
const at = Date.parse('2026-12-18T10:00:00Z') / 1000
const message = (messageId: string, style: 'user' | 'agent', content: string, offset: number, extra = {}) => ({
  messageId, style, content, sessionId: S, timestamp: at + offset, sender: style === 'user' ? 'You' : 'CraftBot', ...extra,
})
dispatchInbound({ type: 'session_list', data: { sessions: [
  { id: S, type: 'chat', title: 'Trip planning', createdAt: '2026-12-18', lastActiveAt: '2026-12-18' },
] } }, store.dispatch, store.getState)
dispatchInbound({ type: 'chat_history', data: { sessionId: S, hasMore: false, messages: [
  message('u1', 'user', 'Plan a weekend in Kyoto for me.', 0),
  message('a1', 'agent', [
    'Day one starts at Fushimi Inari before the crowds arrive, then lunch in Gion.',
    '',
    'Day two is for Arashiyama: the bamboo grove early, then the monkey park.',
  ].join('\n'), 10),
  message('a2', 'agent', 'Book the ryokan at least a month ahead.', 20),
  message('a3', 'agent', 'Which hotel do you prefer?', 30, { options: [{ label: 'Ryokan', value: 'ryokan' }, { label: 'Hotel', value: 'hotel' }] }),
] } }, store.dispatch, store.getState)

Object.assign(window, { fixtureReceive: receive, fixtureRequests: requests })
createRoot(document.getElementById('root')!).render(
  <Provider store={store}><ThemeProvider><MemoryRouter initialEntries={[`/session/${S}`]}><ToastProvider><WebSocketProvider>
    <div style={{ height: '100dvh' }}><Chat sessionId={S} /></div>
  </WebSocketProvider></ToastProvider></MemoryRouter></ThemeProvider></Provider>,
)
