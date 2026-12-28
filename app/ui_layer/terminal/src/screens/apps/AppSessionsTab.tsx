/**
 * An Agent App's sessions, as the browser's panel beside the app lists them:
 * the one its own requests go to first, then its others and the chats it was
 * opened in, by latest activity. The row above them starts a new session.
 * Each opens in the chat beside the app; they are also in the Sessions list.
 */
import { useEffect } from 'react'
import { Box, Text } from 'ink'
import { useTranslation } from 'react-i18next'
import { previewText } from '../../../../browser/frontend/src/features/agentApps/panel/previewText'
import { frameworkKey } from '../../../../browser/frontend/src/features/agentApps/frameworkIdentity'
import { selectLastMessageIdBySession, selectSessionPreview } from '../../../../browser/frontend/src/store/selectors/messages'
import { selectAppSessions } from '../../../../browser/frontend/src/store/selectors/sessions'
import { selectUiState } from '../../../../browser/frontend/src/store/selectors/ui'
import { UI_STATE } from '../../../../browser/frontend/src/store/uiState'
import type { SessionInfo } from '../../../../browser/frontend/src/types'
import type { RegistryApp } from '../../apps/framework'
import { send, useAppSelector } from '../../state/hooks'
import { stripEmoji } from '../../text/emoji'
import { padEnd, truncate, width as cells } from '../../text/width'
import { relativeTime, sessionDate } from '../../text/time'
import { glyphs, ink } from '../../theme/theme'
import { Pointer, rowMetaStyle, rowStyle } from '../../ui/selection'

const NONE: SessionInfo[] = []

/** The app's sessions. While they are `shown`, the newest message of each is
 *  asked for: this connection may not have opened them. */
export function useAppSessionList(app: RegistryApp | undefined, shown: boolean): SessionInfo[] {
  const connected = useAppSelector(s => s.connection.connected)
  const sessions = useAppSelector(s => (app ? selectAppSessions(s, frameworkKey(app.path, app.id)) : NONE))
  const ids = sessions.map(session => session.id).sort().join(' ')
  useEffect(() => {
    if (shown && connected && ids) send('session_previews', { sessionIds: ids.split(' ') })
  }, [shown, connected, ids])
  return sessions
}

export function AppSessionsTab({ sessions, index, columns, rows }: {
  sessions: SessionInfo[]
  /** The selected row; 0 is "New session". */
  index: number
  columns: number
  rows: number
}) {
  const { t } = useTranslation('agentapp')
  const top = Math.max(0, index - rows + 2)
  return (
    <Box flexDirection="column">
      <Box>
        <Pointer selected={index === 0} />
        <Text {...rowStyle(index === 0, true, ink.brand)}>{`+ ${t('panel.new')}`}</Text>
      </Box>
      {sessions.length === 0 ? <Text color={ink.muted}>{`  ${t('panel.noSessions')}`}</Text> : null}
      {sessions.slice(top, top + rows - 1).map((session, i) => (
        <SessionRow key={session.id} session={session} selected={top + i + 1 === index} columns={columns} />
      ))}
    </Box>
  )
}

function SessionRow({ session, selected, columns }: { session: SessionInfo; selected: boolean; columns: number }) {
  const { t, i18n } = useTranslation(['agentapp', 'tui'])
  const preview = useAppSelector(s => selectSessionPreview(s, session.id))
  const busy = useAppSelector(s => s.agent.runStateBySession[session.id] !== undefined)
  const lastId = useAppSelector(s => selectLastMessageIdBySession(s)[session.id])
  const seen = useAppSelector(s => (selectUiState(s, UI_STATE.chat.lastSeenMessageIds) as Record<string, string>)[session.id])
  const g = glyphs()
  const unread = !!lastId && lastId !== seen
  const title = session.type === 'main' ? t('tui:session.main') : session.title || t('tui:session.untitled')
  const at = preview ? new Date(preview.timestamp * 1000) : sessionDate(session.lastActiveAt || session.createdAt)
  const when = busy ? t('agentapp:panel.now') : relativeTime(at, i18n.language)
  const text = preview ? stripEmoji(previewText(preview.content)) : ''
  const last = !text ? t('agentapp:panel.noMessages') : preview?.style === 'user' ? t('agentapp:panel.you', { text }) : text

  const whenCols = Math.min(14, cells(when))
  const tag = session.agentAppMain ? ` ${g.sep} ${t('agentapp:panel.requests')}` : ''
  const titleCols = Math.max(12, Math.floor((columns - whenCols - 6) * 0.45))
  const lastCols = Math.max(0, columns - titleCols - whenCols - 8)
  return (
    <Box>
      <Pointer selected={selected} />
      <Text color={busy ? ink.brand : unread ? ink.info : ink.muted}>{busy ? g.busy : unread ? g.unread : ' '} </Text>
      <Text {...rowStyle(selected, true)}>{padEnd(truncate(title, Math.max(6, titleCols - cells(tag))) + tag, titleCols)}</Text>
      <Text {...rowMetaStyle(selected, true, ink.muted)}>{`  ${padEnd(truncate(last, lastCols), lastCols)}  ${truncate(when, whenCols)}`}</Text>
    </Box>
  )
}
