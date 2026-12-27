import { describe, expect, it, vi } from 'vitest'
import stripAnsi from 'strip-ansi'
import { buildUnits } from '../../src/chat/timeline'
import { backgroundDetail, inBackground } from '../../src/chat/activity'
import { renderBackgroundEnd, renderChunk } from '../../src/render/transcript'
import type { ActionItem } from '../../../browser/frontend/src/types'

// The real catalog loads through the bundler; keys stand in for most labels.
vi.mock('../../src/platform/i18n', () => {
  type Opts = { count?: number; action?: string }
  const words: Record<string, (o: Opts) => string> = {
    'tui:transcript.actions': o => `${o.count} actions`,
    'tui:transcript.background': o => `${o.count} running in the background`,
    'tui:transcript.backgroundDone': () => 'finished in the background',
    'tui:transcript.backgroundFailed': () => 'failed in the background',
    'activity:row.with': o => `with ${o.action}`,
  }
  return {
    default: { t: (key: string, opts: Opts = {}) => words[key]?.(opts) ?? key, language: 'en' },
  }
})

const act = (id: string, extra: Partial<ActionItem> = {}): ActionItem => ({
  id,
  name: 'run_shell',
  status: 'completed',
  itemType: 'action',
  sessionId: 's',
  createdAt: 1000,
  completedAt: 2100,
  description: 'Ran the tests',
  ...extra,
})

const background = (id: string, extra: Partial<ActionItem> = {}): ActionItem =>
  act(id, {
    status: 'running',
    completedAt: undefined,
    input: '{"command":"npm test"}',
    background: { taskId: 't1' },
    ...extra,
  })

describe('background tasks', () => {
  it('knows a row that still runs as a background task', () => {
    expect(inBackground(background('b'))).toBe(true)
    expect(inBackground(act('a'))).toBe(false)
    expect(inBackground(act('r', { status: 'running' }))).toBe(false)
  })

  it('does not hold an idle session\'s chunk open', () => {
    const units = buildUnits([], [act('a'), background('b')], false)
    expect(units).toHaveLength(1)
    expect(units[0].kind === 'chunk' && units[0].final).toBe(true)
    // A running row that is no background task still does.
    const live = buildUnits([], [act('a'), act('r', { status: 'running' })], false)
    expect(live[0].kind === 'chunk' && live[0].final).toBe(false)
  })

  it('prints a chunk with a task still running as running, not done', () => {
    const units = buildUnits([], [act('a'), background('b')], false)
    const line = stripAnsi(renderChunk(units[0] as never, 100)[0])
    expect(line.startsWith('◐ 2 actions')).toBe(true)
    expect(line).toContain('1 running in the background')
  })

  it('prints the task\'s end as a line of its own', () => {
    const done = stripAnsi(renderBackgroundEnd(background('b', { status: 'completed', completedAt: 4000 }), 100))
    expect(done).toBe('✓ Ran the tests · with run shell · finished in the background · 3.0s\n')
    const failed = stripAnsi(
      renderBackgroundEnd(background('b', { status: 'error', error: 'exit 1', completedAt: 4000 }), 100),
    )
    expect(failed.startsWith('✗ Ran the tests · with run shell · exit 1 · failed in the background')).toBe(true)
    // A run the model said nothing about reads as its action's name.
    const plain = stripAnsi(
      renderBackgroundEnd(background('b', { status: 'completed', completedAt: 4000, description: null }), 100),
    )
    expect(plain).toBe('✓ Run shell · finished in the background · 3.0s\n')
  })

  it('shows what a task does now: its sub-agent\'s newest step, else its own line', () => {
    const sub = background('b', {
      name: 'spawn_subagent',
      background: { taskId: 't1', childSessionId: 'sub_1', detail: 'Turn 2: web_search' },
    })
    const steps = {
      sub_1: [act('s1', { name: 'web_search', sessionId: 'sub_1', description: 'Searched for espresso reviews', input: '{"query":"espresso"}' })],
    }
    expect(backgroundDetail(sub, steps)).toBe('Searched for espresso reviews')
    expect(backgroundDetail(sub, {})).toBe('Turn 2: web_search')
  })
})
