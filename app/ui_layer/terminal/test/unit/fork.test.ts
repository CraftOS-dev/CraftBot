import stripAnsi from 'strip-ansi'
import { describe, expect, it } from 'vitest'
import { buildUnits, messagesWithFork } from '../../src/chat/timeline'
import { renderUnit } from '../../src/render/transcript'
import type { ChatMessage, SessionInfo } from '../../../browser/frontend/src/types'

const said = (messageId: string, timestamp: number) => ({ messageId, timestamp, style: 'user', sender: 'You', content: messageId, sessionId: 'copy' }) as ChatMessage
const chat = (id: string, more: Partial<SessionInfo>) => ({ id, type: 'chat', title: id, ...more }) as SessionInfo
const copy = chat('copy', { forkedFrom: { sessionId: 'trip', at: 10 } })
const trip = chat('trip', { title: 'Trip plan' })
const messages = [said('copied', 5), said('new', 20)]

describe('a fork names the chat it came from', () => {
  it('between what it copied and what is said in it', () => {
    const shown = messagesWithFork(messages, [copy, trip], 'copy')
    expect(shown.map(m => m.content)).toEqual(['copied', 'Forked from Trip plan', 'new'])
    const printed = buildUnits(shown, [], false).map(unit => stripAnsi(renderUnit(unit, 60)))
    expect(printed[1]).toContain('Forked from Trip plan')
  })

  it('names Main, and a deleted chat without a name', () => {
    const from = (sessions: SessionInfo[]) => messagesWithFork(messages, sessions, 'copy')[1].content
    expect(from([copy, chat('trip', { type: 'main', title: '' })])).toBe('Forked from Main')
    expect(from([copy])).toBe('Forked from another chat')
  })

  it('leaves every other chat as it is', () => {
    expect(messagesWithFork(messages, [copy, trip], 'trip')).toBe(messages)
  })
})
