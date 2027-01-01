import { getSocketClient } from './socketInstance'

/** Whether this page is in the desktop app's window (desktop/). The mascot on
 *  the desktop is a program of its own, with a page of its own. */
export const inDesktopApp = typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window && location.pathname !== '/desktop.html'

/** Say which window this is, on every connect: CraftBot opens chats for the
 *  mascot in the desktop app, and knows that the mascot is there. */
export function sayHello(client: 'desktop-app' | 'mascot'): void {
  const socket = getSocketClient()
  const hello = () => socket.send('client_hello', { client, protocol: 1, capabilities: [] })
  socket.onOpen(hello)
  if (socket.isConnected) hello()
}

if (inDesktopApp) sayHello('desktop-app')
