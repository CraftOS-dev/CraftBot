// Development-only fixture: approval cards as the backend asks for them.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { configureStore } from '@reduxjs/toolkit'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import security, { type ApprovalRequest } from '../src/store/slices/securitySlice'
import sessions from '../src/store/slices/sessionsSlice'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ApprovalCards } from '../src/components/Chat/ApprovalCard'
import '../src/i18n/config'
import '../src/styles/global.css'

const now = Date.now() / 1000
const ask = (request: Partial<ApprovalRequest>): ApprovalRequest => ({
  id: 'x', session_id: 'main', action_name: '', action_display_name: '', effects: ['send_external'], reason: 'high_risk',
  reason_detail: '', inputs: {}, created_at: now, expires_at: now + 290, ...request,
})
const approvals = [
  ask({ id: 'email', action_name: 'send_gmail', action_display_name: 'Send gmail', inputs: {
    to: 'priya@example.com', subject: 'Meeting moved to 4 PM', cc: 'aman@example.com', attachments: [], html: false,
    body: "Hi Priya,\n\nTomorrow's meeting is now at 4 PM. The link stays the same.\n\nThanks,\nRohan",
  } }),
  ask({ id: 'command', action_name: 'run_shell', action_display_name: 'Run shell', effects: ['execute'], inputs: { command: 'dir' } }),
]
const store = configureStore({
  reducer: { security, sessions },
  preloadedState: { security: { ...security(undefined, { type: '@@init' }), approvals } },
})
createRoot(document.getElementById('root')!).render(
  <Provider store={store}><MemoryRouter><ToastProvider><main style={{ width: 640, padding: 20 }}><ApprovalCards sessionId="main" /></main></ToastProvider></MemoryRouter></Provider>,
)
