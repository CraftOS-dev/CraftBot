import { describe, expect, it } from 'vitest'
import i18n from '../../src/platform/i18n'
import type { MemoryRunRecord, MemoryRunStatus } from '../../../browser/frontend/src/store/slices/memorySettingsSlice'
import { idleStatus, lastRunRows, runDuration, runRows } from '../../src/screens/settings/memoryRun'

const t = i18n.t.bind(i18n) as unknown as (key: string, options?: Record<string, unknown>) => string

const running: MemoryRunStatus = {
  startedAt: '2026-12-24T03:00:00Z', maxItems: 200, progress: 0.43, remainingSeconds: 130, slow: false, step: 2, stepCount: 3,
  steps: [
    { id: 'review', state: 'done', done: 34, total: 34, result: 7 },
    { id: 'cleanup', state: 'active', done: 3, total: 12, result: null },
    { id: 'link', state: 'pending', done: 0, total: null, result: null },
  ],
}
const record: MemoryRunRecord = {
  origin: 'schedule', state: 'completed', startedAt: '2026-12-24T03:00:00Z', endedAt: '2026-12-24T03:04:16Z', eventsStaged: 34,
  eventsProcessed: 30, itemsAdded: 7, itemsUpdated: 0, itemsRemoved: 0, pruning: false, tokens: 1_100_000, error: null,
}
const idle = { enabled: true, lastRun: null, unprocessed: 0, threshold: 25, when: 'today at 3:00 AM', clock: '3:00 AM' }

describe('a memory run', () => {
  it('shows its progress, time left and steps', () => {
    const text = runRows(t, running, 80).map(row => ('text' in row ? row.text : 'value' in row ? `${row.label} ${row.value}` : ''))
    expect(text[0]).toBe('Processing memory Step 2 of 3')
    expect(text[1]).toContain('43%  About 2 min left')
    expect(text.slice(2)).toEqual(['✓ Review new messages  7 memories saved', '◐ Remove outdated memories  3 of about 12 removed', '○ Link people and topics  Waiting'])
  })

  it('says what waits when none works', () => {
    expect(idleStatus(t, idle)).toMatchObject({ title: 'Memory is up to date', detail: 'Next run after 25 more messages', retry: false })
    expect(idleStatus(t, { ...idle, unprocessed: 51 })).toMatchObject({ title: '51 messages waiting', detail: 'Next run today at 3:00 AM' })
    expect(idleStatus(t, { ...idle, enabled: false }).title).toBe('Memory is off')
    expect(idleStatus(t, { ...idle, lastRun: { ...record, state: 'failed', error: 'limit reached' } })).toMatchObject({ detail: 'limit reached', tone: 'error', retry: true })
  })

  it('reports the figures of the last one', () => {
    const rows = lastRunRows(t, record).flatMap(row => (row.kind === 'info' ? [[row.label, row.value, row.detail]] : []))
    expect(rows.slice(1)).toEqual([
      ['Duration', '4 min 16 sec', 'Completed'],
      ['Usage', '1.1M tokens', undefined],
      ['Messages reviewed', '30 of 34', '4 kept for next run'],
      ['Memories added', '7', 'None updated'],
      ['Memories removed', '0', 'Memory was not full'],
    ])
    expect(lastRunRows(t, null)[1]).toMatchObject({ text: 'No runs yet' })
  })

  it('writes durations in units', () => {
    expect([runDuration(45_000), runDuration(3_900_000)]).toEqual(['45 sec', '1 hr 5 min'])
  })
})
