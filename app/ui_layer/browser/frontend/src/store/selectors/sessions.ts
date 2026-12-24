import { createSelector } from '@reduxjs/toolkit'
import type { RootState } from '../index'
import type { SessionInfo } from '../../types'
import { frameworkKey, frameworkSessionIdentity, sessionAppKey } from '../../features/agentApps/frameworkIdentity'

export const selectSessions = (state: RootState): SessionInfo[] =>
  state.sessions.sessions

export const selectMainSession = createSelector(
  selectSessions,
  (sessions): SessionInfo | undefined => sessions.find(s => s.type === 'main'),
)

/** The conversation an Agent App is being built in. It belongs to the app's
 *  build view until the build ends; from then on it is a session like any. */
export const isAppBuild = (session: SessionInfo): boolean =>
  session.type === 'agent_app' && !!(session.agentAppFrameworkPending || session.agentAppBuild?.building)

/** The Agent App a session belongs to, for good: it was started in the app, or
 *  is its main session. Null for a chat, which can show any app. */
export const sessionApp = (session?: SessionInfo) => frameworkSessionIdentity(session?.agentAppFrameworkKey)

/** A conversation of its own: Main, a chat, or a session of an app. The build
 *  of an app is part of that app's view, and a session from before apps had
 *  sessions names no app to open it with. */
export const isConversation = (session: SessionInfo): boolean =>
  session.type !== 'agent_app' || (!isAppBuild(session) && !!sessionApp(session))

const byLatest = (a: SessionInfo, b: SessionInfo) => {
  const aUpdated = a.lastActiveAt || a.createdAt
  const bUpdated = b.lastActiveAt || b.createdAt
  return aUpdated < bUpdated ? 1 : aUpdated > bUpdated ? -1 : 0
}

// Chat & Task: every session but Main, those of Agent Apps too, by latest
// activity (also after reconnecting). Older session records
// can fall back to their creation timestamp.
export const selectChatSessions = createSelector(
  selectSessions,
  (sessions): SessionInfo[] =>
    sessions
      .filter(s => s.type !== 'main' && isConversation(s))
      .sort(byLatest),
)

/** The sessions of an app (its frameworkKey): its main one, then by latest
 *  activity its others and every chat it was opened in. */
export const selectAppSessions = createSelector(
  [selectSessions, (_state: RootState, appKey: string) => appKey],
  (sessions, appKey): SessionInfo[] =>
    sessions
      .filter(s => {
        if (isAppBuild(s)) return false
        const own = sessionApp(s)
        return own ? frameworkKey(own.path, own.appId) === appKey : s.linkedAppKeys?.some(key => sessionAppKey(key) === appKey)
      })
      .sort((a, b) => Number(!!b.agentAppMain) - Number(!!a.agentAppMain) || byLatest(a, b)),
)

export const selectSessionById = (state: RootState, sessionId: string): SessionInfo | undefined =>
  state.sessions.sessions.find(s => s.id === sessionId)

export const selectPendingFrameworkApps = createSelector(selectSessions, sessions =>
  sessions.filter(session => session.type === 'agent_app' && session.agentAppFrameworkPending && !session.agentAppFrameworkKey),
)

/** The build under way of an app the registry already lists (its frameworkKey). */
export const selectAppBuild = (state: RootState, appKey: string): SessionInfo | undefined =>
  selectSessions(state).find(session => isAppBuild(session) && sessionAppKey(session.agentAppFrameworkKey) === appKey)
