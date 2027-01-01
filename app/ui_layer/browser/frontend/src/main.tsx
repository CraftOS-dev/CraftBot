import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { Provider as ReduxProvider } from 'react-redux'
import App from './App'
import { MascotColorsOnPage } from './features/mascot'
import { WebSocketProvider } from './contexts/WebSocketContext'
import { WorkspaceProvider } from './contexts/WorkspaceContext'
import { ThemeProvider } from './contexts/ThemeContext'
import { ToastProvider } from './contexts/ToastContext'
import { store } from './store'
import { startPresence } from './store/socket/presence'
import { startPerfMonitor } from './utils/perfMonitor'
import { keepPhoneNotified } from './utils/phoneNotifications'
import './i18n/config'
import './styles/global.css'

startPerfMonitor()
startPresence()
void keepPhoneNotified()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ReduxProvider store={store}>
      <BrowserRouter>
        <ThemeProvider>
          <ToastProvider>
            <WebSocketProvider>
              <WorkspaceProvider>
                <MascotColorsOnPage />
                <App />
              </WorkspaceProvider>
            </WebSocketProvider>
          </ToastProvider>
        </ThemeProvider>
      </BrowserRouter>
    </ReduxProvider>
  </React.StrictMode>,
)
