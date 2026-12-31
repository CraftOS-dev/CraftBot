// Real chat and store with an offline transport: the cards an agent puts in
// the chat, as the server makes them (fixtures/chat-cards.json, checked by
// tests/test_chat_cards.py). ?card=email&width=360 picks the card and the
// chat's width; ?theme=light the theme.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { ToastProvider } from '../src/contexts/ToastContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import type { ChatCard } from '../src/types'
import cards from './fixtures/chat-cards.json'
import '../src/styles/global.css'

const query = new URLSearchParams(location.search)
localStorage.setItem('craftbot.ui.theme', JSON.stringify(query.get('theme') ?? 'dark'))
const client = getSocketClient()
const pressed: Record<string, unknown>[] = []
const transport = { online: true }
client.connect = () => {}
client.sendString = () => {}
client.send = () => {}
client.sendNow = (type, data = {}) => {
  if (transport.online) pressed.push({ type, ...data })
  return transport.online
}
Object.defineProperty(client, 'isConnected', { get: () => true })
const { store } = await import('../src/store')
const { Chat } = await import('../src/components/Chat/Chat')
const { dispatchInbound } = await import('../src/store/socket/messageRegistry')
const receive = (type: string, data: unknown) => dispatchInbound({ type, data }, store.dispatch, store.getState)

await i18n.changeLanguage('en')
store.dispatch(setConnected(true))
const card = (cards as unknown as Record<string, ChatCard>)[query.get('card') ?? 'email']
for (const id of ['dest', 'fork']) {
  receive('chat_history', {
    sessionId: id,
    hasMore: false,
    messages: [{ messageId: `m-${id}`, sessionId: id, sender: 'CraftBot', style: 'agent', timestamp: 1, content: 'Here it is.', card }],
  })
}
const change = (state: Partial<ChatCard['state']>) =>
  receive('chat_card_changed', { card: { ...card, state: { ...card.state, ...state } } })

function Page() {
  const [session, setSession] = React.useState('dest')
  const { pathname, search } = useLocation()
  return <div style={{ height: '100dvh', width: Number(query.get('width')) || undefined, display: 'flex', flexDirection: 'column' }}>
    <nav>{['dest', 'fork'].map(id => <button key={id} onClick={() => setSession(id)}>Show {id}</button>)}<output aria-label="Page">{pathname + search}</output></nav>
    <div style={{ flex: 1, minHeight: 0 }}><Chat key={session} sessionId={session} /></div>
  </div>
}
Object.assign(window, { fixture: { pressed, transport, change } })
createRoot(document.getElementById('root')!).render(
  <Provider store={store}><ThemeProvider><MemoryRouter initialEntries={['/session/dest']}><ToastProvider><WebSocketProvider>
    <Page />
  </WebSocketProvider></ToastProvider></MemoryRouter></ThemeProvider></Provider>,
)
