import { beforeEach, describe, expect, it } from 'vitest'
import { receive } from './inbound'
import stripAnsi from 'strip-ansi'
import { bareLinkParts, renderMarkdown } from '../../src/render/markdown'
import { renderMessage } from '../../src/render/transcript'
import { passagesOf, quoteOf } from '../../src/screens/viewTranscript'
import { commentsOf, onDraftSession, sendChat, setComments } from '../../src/chat/intents'
import { store } from '../../src/state/store'
import { getSocketClient } from '../../../browser/frontend/src/store/socket/socketInstance'
import { appDraftId } from '../../../browser/frontend/src/features/agentApps/frameworkIdentity'
import { setUiState } from '../../../browser/frontend/src/store/slices/uiSlice'
import { selectUiState } from '../../../browser/frontend/src/store/selectors/ui'
import { UI_STATE } from '../../../browser/frontend/src/store/uiState'
import { relativeTime, sessionDate } from '../../src/text/time'

const plain = (md: string) => renderMarkdown(md, 80).map(l => stripAnsi(l)).join('\n')
/** The address a line links to, from its hyperlink sequence or its text. */
const text = (md: string) => plain(md).replace(/\u001B\]8;[^\u0007\u001B]*(?:\u0007|\u001B\\)/g, '')

describe('bare links', () => {
  it('end where the address ends, and the text after them stays', () => {
    const source = '日記アプリ、開いたよ（http://127.0.0.1:3110/）。もし画面が出てなかったら、見てみてね。'
    expect(text(source)).toBe(source)
    expect(bareLinkParts({ text: 'http://127.0.0.1:3110/）。もし画面が', href: 'http://127.0.0.1:3110/）。もし画面が' })).toEqual([
      ['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/'],
      ['）。もし画面が', null],
    ])
    expect(bareLinkParts({ text: 'www.example.com）です', href: 'http://www.example.com）です' })[0]).toEqual(['www.example.com', 'http://www.example.com'])
  })

  it('leave written links and plain addresses as they were', () => {
    expect(text('see https://example.com/a_(b) now')).toBe('see https://example.com/a_(b) now')
    expect(text('[docs](https://example.com)')).toBe('docs (https://example.com)')
  })
})

describe('passages of a message', () => {
  const content = 'Day one starts at Fushimi Inari before the crowds arrive, then lunch.\n\n- Book the ryokan\n- Pack light\n\n```\nnpm test\n```'

  it('cover the message as it is drawn, one per paragraph, item and code line', () => {
    const columns = 40
    const passages = passagesOf(content, columns)
    expect(passages.map(p => p.text)).toEqual([
      'Day one starts at Fushimi Inari before the crowds arrive, then lunch.', '• Book the ryokan', '• Pack light', 'npm test',
    ])
    const rows = renderMessage({ sender: 'A', content, style: 'agent', timestamp: 0, messageId: 'm', sessionId: 's' }, columns).map(l => stripAnsi(l))
    for (const p of passages) {
      const drawn = rows.slice(p.start, p.end).map(r => r.slice(2).trim()).join(' ')
      expect(drawn).toContain(p.text.split(' ').slice(0, 2).join(' '))
    }
    expect(passages[0].end - passages[0].start).toBeGreaterThan(1)
  })

  it('join into one quote in either direction', () => {
    const passages = passagesOf(content, 60)
    expect(quoteOf(passages, 2, 1)).toBe('• Book the ryokan\n• Pack light')
  })
})

describe('sending', () => {
  let sent: { type: string; fields: Record<string, unknown> }[]
  beforeEach(() => {
    sent = []
    getSocketClient().send = ((type: string, fields: Record<string, unknown>) => sent.push({ type, fields })) as never
  })

  it('puts comments under the text, each below its passage, and clears them', async () => {
    setComments('s1', [{ quote: 'Pack light', comment: 'I need my camera.' }])
    await sendChat('Please revise.', 's1')
    expect(sent[0].fields.content).toBe('Please revise.\n\n> Pack light\n\nI need my camera.')
    expect(commentsOf('s1')).toEqual([])
  })

  it('sends the effort chosen for a new chat with its first message, once', async () => {
    store.dispatch(setUiState(UI_STATE.chat.draftReasoningEffort('new'), 'high'))
    await sendChat('hello', 'new')
    expect(sent[0].fields.reasoningEffort).toBe('high')
    await receive({ type: 'session_created', data: { session: { id: 'c1', title: 'hello', type: 'chat' }, clientId: sent[0].fields.clientId } })
    expect(selectUiState(store.getState(), UI_STATE.chat.draftReasoningEffort('new'))).toBeNull()
  })

  it("starts a session in an app from the app's own draft and says which it became", async () => {
    const draft = appDraftId('C:/apps/kanban', 'kanban')
    const made: string[][] = []
    const off = onDraftSession((from, to) => made.push([from, to]))
    const appView = { path: 'C:/apps/kanban', appId: 'kanban', name: 'Kanban', title: 'Boards' }
    await sendChat('add a card', draft, [], undefined, [], appView)
    expect(sent[0].fields).toMatchObject({ sessionId: draft, agentApp: { path: 'C:/apps/kanban', appId: 'kanban' }, appView })
    expect(sent[0].fields).not.toHaveProperty('reasoningEffort')
    await receive({ type: 'session_created', data: { session: { id: 'a1', title: 'add a card', type: 'agent_app' }, clientId: sent[0].fields.clientId } })
    expect(made).toEqual([[draft, 'a1']])
    off()
  })
})

describe('session times', () => {
  it('are UTC when they do not say so', () => {
    expect(sessionDate('2026-12-24T14:00:00.000').toISOString()).toBe('2026-12-24T14:00:00.000Z')
    expect(sessionDate('2026-12-24T14:00:00+09:00').toISOString()).toBe('2026-12-24T05:00:00.000Z')
    expect(relativeTime(sessionDate('2026-12-24T13:00:00'), 'en', Date.parse('2026-12-24T14:00:00Z'))).toBe('1 hr. ago')
  })
})
