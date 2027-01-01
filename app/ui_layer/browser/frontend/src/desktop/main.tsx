import React from 'react'
import ReactDOM from 'react-dom/client'
import { Provider as ReduxProvider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { ToastProvider } from '../contexts/ToastContext'
import { WebSocketProvider } from '../contexts/WebSocketContext'
import { MascotAgentProvider, MascotColorsOnPage } from '../features/mascot'
import { store } from '../store'
import { sayHello } from '../store/socket/desktopApp'
import { startPresence } from '../store/socket/presence'
import '../i18n/config'
import '../styles/global.css'
import './page.css'
import { host } from './bridge'
import { DesktopPage } from './Desktop'

// The mascot on the desktop: the same store, connection and mascot as the
// browser UI, in a see-through window of its own (desktop/mascot).

// The system's light or dark: it stands on the user's desktop, not in the UI.
const dark = window.matchMedia('(prefers-color-scheme: dark)')
const applyTheme = () => document.documentElement.setAttribute('data-theme', dark.matches ? 'dark' : 'light')
applyTheme()
dark.addEventListener('change', applyTheme)

host.loaded()
sayHello('mascot')
startPresence()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ReduxProvider store={store}>
      <MemoryRouter>
        <ToastProvider>
          <WebSocketProvider>
            <MascotColorsOnPage />
            <MascotAgentProvider>
              <DesktopPage />
            </MascotAgentProvider>
          </WebSocketProvider>
        </ToastProvider>
      </MemoryRouter>
    </ReduxProvider>
  </React.StrictMode>,
)
