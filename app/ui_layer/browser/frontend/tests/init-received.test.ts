import { test, expect } from '@playwright/test'
import { configureStore } from '@reduxjs/toolkit'
import connection from '../src/store/slices/connectionSlice'
import { dispatchInbound } from '../src/store/socket/messageRegistry'
import type { SocketEnvelope } from '../src/store/socket/types'

// The splash (App.tsx) waits for the backend's first `init`. It used to learn
// of it from a listener the WebSocket provider adds in a useEffect, after the
// first render: an `init` that arrived sooner (a warm backend, a slow first
// render) was applied to the store but never seen there, and the splash said
// "backend isn't responding" after 90 seconds. The flag now lives in the
// store, set by the registry handler that every inbound message goes through,
// whether or not any React listener exists yet.

test('init is recorded in the store before any React listener subscribes', () => {
  const store = configureStore({ reducer: { connection } })
  expect(store.getState().connection.initReceived).toBe(false)

  const init = { type: 'init', data: { version: '1.4.5' } } as SocketEnvelope
  dispatchInbound(init, store.dispatch as never, store.getState as never)

  expect(store.getState().connection.initReceived).toBe(true)
  expect(store.getState().connection.version).toBe('1.4.5')
})

test('a later reconnect keeps the splash dismissed', () => {
  const store = configureStore({ reducer: { connection } })
  const init = { type: 'init', data: { version: '1.4.5' } } as SocketEnvelope
  dispatchInbound(init, store.dispatch as never, store.getState as never)
  dispatchInbound({ type: 'init', data: {} } as SocketEnvelope, store.dispatch as never, store.getState as never)
  expect(store.getState().connection.initReceived).toBe(true)
})
