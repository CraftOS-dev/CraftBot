declare global {
  interface Window {
    /**
     * Written into index.html by whichever server delivers it (run.py's static
     * server, or the backend itself) with the backend port this run actually
     * uses and the mascot's colors (null: the original ones). Absent under the
     * Vite dev server.
     * On a phone it holds the phone's id instead of the port (app/phone/relay.py).
     */
    __CRAFTBOT__?: { backendPort?: number | string; phone?: string; mascotColors?: unknown }
  }
}

/**
 * The id of the phone this page is open on; undefined on the computer. A phone
 * reaches everything at the page's own address, and nothing else on the
 * computer (no Agent App on a port of its own).
 */
export const phoneId: string | undefined =
  typeof window === 'undefined' ? undefined : window.__CRAFTBOT__?.phone

/**
 * The backend port to connect to.
 *
 * A production bundle is compiled once with VITE_BACKEND_PORT baked in, but
 * the backend can run on another port (--backend-port, or a busy 7926), so
 * the port the serving process injects at runtime wins. The build-time value
 * remains for the Vite dev server, which run.py starts with the right port.
 */
function backendPort(): string | undefined {
  if (phoneId) return undefined
  const injected = window.__CRAFTBOT__?.backendPort
  if (injected) return String(injected)
  return import.meta.env.VITE_BACKEND_PORT
}

/**
 * On a phone, where the WebSocket goes once the computer's automatic address
 * changed; null while that is still the page's own. The page stays at the
 * address it started with, and what it asks for is passed on (app/phone/sw.js),
 * but a WebSocket goes there directly, with a ticket that works once.
 */
async function phoneSocketUrl(): Promise<string | null> {
  const reply = await fetch('/phone/socket', { method: 'POST' })
  // Not signed in any more, and it could not sign in again: the page that
  // comes instead says what to do.
  if (reply.status === 401) window.location.reload()
  if (!reply.ok) throw new Error(`phone socket request failed: ${reply.status}`)
  return ((await reply.json()) as { url: string | null }).url
}

/**
 * Resolve the WebSocket URL for connecting to the backend.
 *
 * In development (Vite dev server), the proxy forwards /ws to the backend,
 * so we use window.location.host.
 *
 * In production (run.py's static server), the frontend is served on a
 * different port than the backend, so it connects to the backend port
 * directly.
 */
export async function getWsUrl(): Promise<string> {
  const elsewhere = phoneId && await phoneSocketUrl()
  if (elsewhere) return elsewhere
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const port = backendPort()
  if (port && port !== window.location.port) {
    // Connect directly to backend port
    return `${protocol}//${window.location.hostname}:${port}/ws`
  }
  // Dev mode: proxy handles it
  return `${protocol}//${window.location.host}/ws`
}

/**
 * WebSocket subprotocols carrying the backend's per-process session token.
 *
 * The token comes from a same-origin fetch (proxied to the backend in dev and
 * static-server modes); the backend never sends CORS headers for it, so other
 * sites can't read it. Fetched on every connect: a restarted backend has a
 * new token.
 */
export async function getWsProtocols(): Promise<string[]> {
  const resp = await fetch('/api/session-token', { cache: 'no-store' })
  if (!resp.ok) throw new Error(`session token request failed: ${resp.status}`)
  const { token } = (await resp.json()) as { token: string }
  return ['craftbot', `craftbot-auth.${token}`]
}

/**
 * Resolve the base URL for API requests to the backend.
 */
export function getApiBaseUrl(): string {
  const port = backendPort()
  if (port && port !== window.location.port) {
    return `${window.location.protocol}//${window.location.hostname}:${port}`
  }
  return ''
}
