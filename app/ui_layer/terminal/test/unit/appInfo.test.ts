import { describe, expect, it } from 'vitest'
import i18n from '../../src/platform/i18n'
import { infoLines, stepLabel, type AppInfo, type InfoLine } from '../../src/apps/appInfo'
import type { RegistryApp } from '../../src/apps/framework'

const t = i18n.t.bind(i18n) as unknown as (key: string, options?: Record<string, unknown>) => string
const app = { path: 'C:/apps/kanban', id: 'kanban', name: 'Kanban', status: 'running', url: 'http://127.0.0.1:3110' } as unknown as RegistryApp
const options = { checking: false, bytes: (n: number) => `${n} B`, keys: { check: 'x', update: 'u' } }
const facts = (lines: InfoLine[]) => Object.fromEntries(lines.flatMap(line => (line.kind === 'fact' ? [[line.label, line.note ? `${line.value} | ${line.note}` : line.value]] : [])))

describe('app info', () => {
  it('lists what is known and leaves out what is not', () => {
    const lines = infoLines(t, app, { about: 'Cards on a board', version: '1.2.0', adapter: '0.4.0', adapterUpdate: '0.5.0', dataBytes: 512, transports: ['http', 'cli'], integrations: [], source: { kind: 'marketplace' } } as AppInfo, options)
    expect(lines[0]).toEqual({ kind: 'heading', text: 'About' })
    expect(facts(lines)).toMatchObject({
      App: '1.2.0', 'A2App adapter': '0.4.0 | u Update to 0.5.0', Address: '127.0.0.1:3110', Data: '512 B',
      'Not checked yet': ' | x Check now', 'Sign-in': 'Not needed', 'Agents connect by': 'HTTP, Command line', 'Installed from': 'Marketplace', Folder: 'C:/apps/kanban',
    })
    expect(facts(lines)).not.toHaveProperty('Database')
  })

  it('shows the steps of a safety check, with what failed', () => {
    const check = { ok: false, at: '2026-12-24T00:00:00Z', steps: [{ name: 'build (npm)', state: 'passed' as const, detail: '' }, { name: 'transports', state: 'failed' as const, detail: 'no /mcp' }, { name: 'kanban self-tests', state: 'unchecked' as const, detail: '' }] }
    const lines = infoLines(t, app, { check } as AppInfo, options)
    expect(lines.filter(line => line.kind === 'step')).toEqual([
      { kind: 'step', state: 'passed', text: 'The app builds', detail: undefined },
      { kind: 'step', state: 'failed', text: 'Agents can connect the way the app says', detail: 'no /mcp' },
      { kind: 'step', state: 'unchecked', text: 'The self-tests pass (not checked)', detail: undefined },
    ])
    expect(infoLines(t, app, { check } as AppInfo, { ...options, checking: true }).some(line => line.kind === 'step')).toBe(false)
    expect(stepLabel(t, 'something new')).toBe('something new')
  })

  it('has no check and no folder for an app on another host', () => {
    const lines = infoLines(t, { ...app, connection: { origin: 'https://x' } } as unknown as RegistryApp, { account: 'me' } as AppInfo, options)
    expect(facts(lines)).toMatchObject({ 'Signed in as': 'me' })
    expect(facts(lines)).not.toHaveProperty('Folder')
    expect(lines.some(line => line.kind === 'heading' && line.text === 'Safety check')).toBe(false)
  })
})
