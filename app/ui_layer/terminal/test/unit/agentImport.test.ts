/** Import from another agent: what is ticked at first and what is said. */
import { describe, expect, it } from 'vitest'
import {
  firstChoice,
  isEmptyChoice,
  knownLines,
  resultLines,
  slotsText,
  staysLines,
  type ImportPlan,
} from '../../../browser/frontend/src/pages/Settings/agentImport'

const t = (key: string, options?: Record<string, unknown>) =>
  [key.replace('settings:agentImport.', ''), ...(options ? [JSON.stringify(options)] : [])].join(' ')

const daily = { frequency: 'daily' as const, time: '08:30', day: null }
const PLAN: ImportPlan = {
  app: 'OpenClaw',
  name: 'Molty',
  path: '/molty',
  persona: 'new',
  about: 'edited',
  memoryEnabled: true,
  memory: { new: 2, known: 3 },
  notes: { new: 40, known: 0 },
  skills: [{ id: 'invoice', name: 'invoice', known: false }, { id: 'old', name: 'old', known: true }],
  schedules: [
    { id: 'a', name: 'Brief', known: false, slots: [daily], enabled: true },
    { id: 'b', name: 'Paused', known: false, slots: [daily], enabled: false },
  ],
  tools: [{ id: 'docs', name: 'docs', known: false, needs: ['Authorization'] }],
  stays: {
    schedules: [{ name: 'Often', reason: 'often' }],
    schedulesUnread: false,
    tools: [],
    channels: ['Telegram'],
    bundledSkills: 0,
    secretLines: 1,
  },
}

describe('firstChoice', () => {
  it('takes what is new and leaves what the user decided or may not expect', () => {
    expect(firstChoice(PLAN)).toEqual({
      persona: true,
      about: false, // changed here since: the import would replace that
      name: false,
      memory: true,
      notes: false,
      skills: ['invoice'],
      schedules: ['a'], // the other one is off in the old app
      tools: ['docs'],
    })
  })

  it('leaves memory alone while it is off', () => {
    expect(firstChoice({ ...PLAN, memoryEnabled: false }).memory).toBe(false)
  })

  it('knows when nothing is chosen', () => {
    const choice = firstChoice(PLAN)
    expect(isEmptyChoice(choice)).toBe(false)
    expect(isEmptyChoice({ ...choice, persona: false, memory: false, skills: [], schedules: [], tools: [] })).toBe(true)
  })
})

describe('what is said', () => {
  it('names what is here and what stays', () => {
    expect(knownLines(PLAN, t)).toEqual(['memory {"count":3}', 'skills {"count":1}: old'])
    expect(staysLines(PLAN, t)).toEqual([
      'stays.often {"name":"Often"}',
      'stays.channels {"names":"Telegram"}',
      'stays.secrets {"count":1}',
      'stays.always',
    ])
  })

  it('writes the times of a schedule', () => {
    expect(slotsText([daily, { frequency: 'hourly', time: '00:05', day: null }], t)).toBe(
      'when.daily {"time":"08:30","minute":"30","day":null} and when.hourly {"time":"00:05","minute":"05","day":null}',
    )
  })

  it('tells what was done and what was not', () => {
    const { done, failed } = resultLines(
      { persona: true, skills: { added: ['invoice'], failed: [{ name: 'x', reason: 'blocked' }] }, errors: [{ part: 'memory', reason: 'off' }] },
      t,
    )
    expect(done).toEqual(['done.persona', 'done.skills {"names":"invoice"}'])
    expect(failed).toEqual(['x: blocked', 'memoryPart: off'])
  })
})
