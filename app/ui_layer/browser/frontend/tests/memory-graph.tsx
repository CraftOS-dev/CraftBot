// The Memory page with the real store; the test sends the backend's replies,
// one by one and in the order it wants. No backend, no user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'

const client = getSocketClient()
client.connect = () => {}
client.sendString = () => {}
client.send = () => {}
Object.defineProperty(client, 'isConnected', { get: () => true })
const { store } = await import('../src/store')
const { MemoryPage } = await import('../src/pages/Memory')
const { dispatchInbound } = await import('../src/store/socket/messageRegistry')
await i18n.changeLanguage('en')
store.dispatch(setConnected(true))
Object.assign(window, { memoryReceive: (envelope: { type: string; data: unknown }) => dispatchInbound(envelope, store.dispatch, store.getState) })

createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}>
  <ThemeProvider><ToastProvider>
    <div style={{ height: '100dvh', display: 'flex' }}><MemoryPage /></div>
  </ToastProvider></ThemeProvider>
</Provider></React.StrictMode>)
