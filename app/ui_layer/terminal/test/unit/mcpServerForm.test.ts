/**
 * Settings > MCP: what the browser's server editor sends (#185). Secrets are
 * write-only, so a stored value left empty is sent as null (keep it) and a
 * removed row is left out (delete it).
 */
import { describe, expect, it } from 'vitest'
import {
  buildServerForm,
  initialEnvKeys,
  initialHeaderRows,
  initialUrl,
  type FormInput,
} from '../../../browser/frontend/src/pages/Settings/mcpServerForm'
import type { MCPServerConfig } from '../../../browser/frontend/src/store/slices/mcpSettingsSlice'

const input = (overrides: Partial<FormInput> = {}): FormInput => ({
  mode: 'edit',
  name: 'remote',
  description: '',
  transport: 'http',
  url: '',
  urlKept: true,
  command: '',
  args: '',
  savedArgs: 0,
  clearArgs: false,
  timeout: '',
  headers: [],
  env: [],
  ...overrides,
})

const server = (overrides: Partial<MCPServerConfig> = {}): MCPServerConfig => ({
  name: 'remote',
  description: '',
  enabled: true,
  transport: 'http',
  action_set: 'mcp_remote',
  env: {},
  ...overrides,
})

const formOf = (overrides: Partial<FormInput>) => {
  const result = buildServerForm(input(overrides))
  if (!('form' in result)) throw new Error(`no form: ${JSON.stringify(result)}`)
  return result.form
}

describe('headers', () => {
  const kept = { name: 'X-Kept', value: '', stored: true }

  it.each(['stdio', 'sse', 'websocket', 'http'] as const)(
    'are sent on %s, so a header deleted in the editor stays deleted',
    transport => {
      // X-Gone was deleted from the rows before saving as `transport`.
      const form = formOf({ transport, command: 'srv', url: 'https://h/mcp', headers: [kept] })
      expect(form.headers).toEqual([{ name: 'X-Kept', value: null }])
    },
  )

  it('with every row deleted, are sent as an empty list (not left out)', () => {
    expect(formOf({ transport: 'stdio', command: 'srv', headers: [] }).headers).toEqual([])
  })

  it('are checked for duplicates on every transport', () => {
    const rows = [
      { name: 'X-Key', value: 'a', stored: false },
      { name: 'x-key', value: 'b', stored: false },
    ]
    for (const transport of ['stdio', 'http'] as const) {
      expect(buildServerForm(input({ transport, command: 'srv', headers: rows }))).toEqual({
        error: 'duplicate',
        name: 'x-key',
      })
    }
  })

  it('send typed values, and null for an untouched stored value', () => {
    const form = formOf({
      headers: [kept, { name: 'X-New', value: 'v', stored: false }, { name: ' ', value: 'x', stored: false }],
    })
    expect(form.headers).toEqual([
      { name: 'X-Kept', value: null },
      { name: 'X-New', value: 'v' },
    ])
  })

  it('timeout is http only', () => {
    expect(formOf({ timeout: '45' }).timeout).toBe(45)
    expect('timeout' in formOf({ transport: 'stdio', command: 'srv', timeout: '45' })).toBe(false)
  })
})

describe('env rows the editor starts with', () => {
  it('add an empty row for each needed key env does not list', () => {
    const s = server({ env: { SET: true, EMPTY: false }, missing_env: ['EMPTY', 'TOKEN'] })
    expect(initialEnvKeys(s)).toEqual([
      ['SET', true],
      ['EMPTY', false],
      ['TOKEN', false],
    ])
  })

  it('are just env without missing keys', () => {
    expect(initialEnvKeys(server({ env: { A: true } }))).toEqual([['A', true]])
    expect(initialEnvKeys(null)).toEqual([])
  })
})

describe('url', () => {
  it('is pre-filled only when it is the stored URL', () => {
    expect(initialUrl(server({ url: 'https://h/mcp', url_redacted: false }))).toBe('https://h/mcp')
    expect(initialUrl(server({ url: 'https://h/mcp', url_redacted: true }))).toBe('')
    expect(initialUrl(server({ url: null }))).toBe('')
  })

  it('left empty on edit keeps the stored one (null)', () => {
    expect(formOf({ url: '', urlKept: true }).url).toBeNull()
    expect(buildServerForm(input({ url: '', urlKept: false }))).toEqual({ error: 'urlRequired' })
  })
})

describe('the rest of the form', () => {
  it('needs a name', () => {
    expect(buildServerForm(input({ name: '  ' }))).toEqual({ error: 'nameRequired' })
  })

  it('keeps saved stdio arguments unless new ones are typed', () => {
    expect(formOf({ transport: 'stdio', command: 'srv', savedArgs: 2 }).args).toBeNull()
    expect(formOf({ transport: 'stdio', command: 'srv', args: 'a\n b \n\n' }).args).toEqual(['a', 'b'])
  })

  it('removes saved stdio arguments when asked, instead of keeping them', () => {
    expect(formOf({ transport: 'stdio', command: 'srv', savedArgs: 2, clearArgs: true }).args).toEqual([])
    // Typed arguments replace the saved ones either way.
    expect(formOf({ transport: 'stdio', command: 'srv', savedArgs: 2, clearArgs: true, args: 'x' }).args).toEqual(['x'])
  })
})

describe('header rows the editor starts with', () => {
  it('ask for a value for a header that has none, and keep the others', () => {
    const s = server({
      headers: [
        { name: 'Authorization', uses: [] },
        { name: 'X-Api-Key', uses: ['KEY'] },
      ],
      blank_headers: ['Authorization'],
    })
    expect(initialHeaderRows(s)).toEqual([
      ['Authorization', false, []],
      ['X-Api-Key', true, ['KEY']],
    ])
  })

  it('a blank header left empty is sent as empty, not as "keep"', () => {
    const form = formOf({
      headers: [
        { name: 'Authorization', value: '', stored: false },
        { name: 'X-Api-Key', value: '', stored: true },
      ],
    })
    expect(form.headers).toEqual([
      { name: 'Authorization', value: '' },
      { name: 'X-Api-Key', value: null },
    ])
  })
})
