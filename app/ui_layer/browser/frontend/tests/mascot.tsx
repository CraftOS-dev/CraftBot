// The user's CraftBot where it is seen: the real sidebar, chat and settings
// with the real store. The test plays the backend. No user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'
import layoutStyles from '../src/components/layout/Layout.module.css'

const query = new URLSearchParams(location.search)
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
const { ChatPage } = await import('../src/pages/Chat/ChatPage')
const { SettingsPage } = await import('../src/pages/Settings/SettingsPage')
const { NavBar } = await import('../src/components/layout/NavBar')
const { ChatPrewarm, prewarmChat, warmedRowHeight } = await import('../src/components/Chat/ChatPrewarm')
const { TourProvider } = await import('../src/tour')
await i18n.changeLanguage(query.get('lang') || 'en')
/** A message from the backend, through the socket's own path. */
const receive = (type: string, data: unknown) => handlers.forEach(handler => handler({ type, data }))

store.dispatch(setConnected(true))
const session = (id: string, title: string) => ({ id, type: id === 'main' ? 'main' : 'chat', title, createdAt: '2026-12-20', lastActiveAt: '2026-12-20', shownAppKey: null, linkedAppKeys: [] })
const desktopMascot = { on: false, size: 'medium', speaks: 'news', walks: false, hideInFullScreen: true, private: false, shortcut: 'Ctrl+Shift+Space', status: 'off', reason: null, shortcutFree: true }
receive('init', { agentName: query.get('name') || 'Pixel', mascotColors: null, desktopMascot, status: '', agentState: 'idle', sessions: [session('main', 'Main'), session('kyoto', 'Trip to Kyoto'), session('report', 'Weekly report')], messages: [], actions: [], busySessions: [] })
let at = 1797000000
const message = (sessionId: string, style: string, content: string, more = {}) => ({ messageId: `m${++at}`, sessionId, sender: style === 'user' ? 'You' : 'Pixel', style, content, timestamp: at, ...more })
receive('chat_history', { sessionId: 'kyoto', hasMore: false, messages: [
  message('kyoto', 'user', 'Can you plan a trip to Kyoto in April?'),
  message('kyoto', 'agent', 'Yes. April is cherry blossom season, so hotels fill up early. I suggest five days: three in Kyoto, one in Nara and one in Osaka.'),
  message('kyoto', 'agent', 'Shall I look for flights?'),
] })
receive('chat_history', { sessionId: 'report', hasMore: false, messages: [message('report', 'agent', 'Your report is ready.')] })
receive('settings_get', { success: true, settings: { agentName: query.get('name') || 'Pixel', language: 'en', mascotColors: null } })
Object.assign(window, {
  prewarmChat, warmedRowHeight,
  mascotRequests: requests, mascotReceive: receive, mascotRules: await import('@mascot/mascotColors'), desktopMascot,
  mascotSay: (sessionId: string, style: string, content: string, more?: object) => receive('chat_message', message(sessionId, style, content, more)),
})

function Session() { return <ChatPage sessionId={useParams().id!} /> }
function Go() { Object.assign(window, { mascotGo: useNavigate() }); return null }
createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}><MemoryRouter initialEntries={[query.get('route') || '/session/kyoto']}>
  <ThemeProvider><ToastProvider><WebSocketProvider><TourProvider autoStartEnabled={false}><MascotColorsOnPage /><MascotAgentProvider><Go />{query.has('prewarm') && <ChatPrewarm />}
    <div className={layoutStyles.layout}>
      <aside className={layoutStyles.sidebar}><NavBar collapsed={false} onToggleCollapsed={() => {}} /></aside>
      <main className={layoutStyles.content}><Routes>
        <Route path="/session/:id" element={<Session />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Routes></main>
    </div>
  </MascotAgentProvider></TourProvider></WebSocketProvider></ToastProvider></ThemeProvider>
</MemoryRouter></Provider></React.StrictMode>)
