export const frameworkKey = (path: string, id: string) => `framework:${JSON.stringify([path, id])}`
export const frameworkRoute = (path: string, id: string) => `/framework-app?${new URLSearchParams({ path, id })}`

/** A new session in an app, not written in yet: the app beside an empty chat. */
export const newSessionRoute = (path: string, id: string) => `/session/new?${new URLSearchParams({ path, id })}`

/** An app's identity as a session saves it: the profile, then path and id. */
export function frameworkSessionIdentity(key?: string | null): { path: string; appId: string } | null {
  try {
    const [, path, appId] = JSON.parse(key || '')
    return typeof path === 'string' && path && typeof appId === 'string' && appId ? { path, appId } : null
  } catch { return null }
}

/** The app a session's saved identity names, as its frameworkKey; '' for none. */
export function sessionAppKey(key?: string | null): string {
  const identity = frameworkSessionIdentity(key)
  return identity ? frameworkKey(identity.path, identity.appId) : ''
}

// A session nobody has written in yet has no id. The New Task page's is
// "new"; each Agent App has its own, in its panel's input and its new session
// page. Its first message makes the real session (WebSocketContext).
const APP_DRAFT = 'new:framework:'

/** The unsent session of an app. */
export const appDraftId = (path: string, id: string) => `new:${frameworkKey(path, id)}`

export const isDraftSession = (sessionId: string) => sessionId === 'new' || sessionId.startsWith(APP_DRAFT)

/** The app an unsent session is for; null on the New Task page. */
export function draftSessionApp(sessionId: string): { path: string; appId: string } | null {
  if (!sessionId.startsWith(APP_DRAFT)) return null
  const [path, appId] = JSON.parse(sessionId.slice(APP_DRAFT.length)) as [string, string]
  return { path, appId }
}
