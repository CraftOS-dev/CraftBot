/**
 * Settings > MCP: env editing is write-only (#185). The backend sends only
 * which env keys are set, never their values, so the form starts empty and
 * an empty field must mean "keep the stored value", never "set it to ''".
 */
import { describe, expect, it } from 'vitest'
// Sets the client config, which connectKit reads when it loads.
import './inbound'
import { noticeLines } from '../../src/screens/settings/connectKit'
import { envFormKeys, envKeysToSave, needsConfig } from '../../src/screens/settings/mcpEnv'
import type { MCPServerConfig } from '../../../browser/frontend/src/store/slices/mcpSettingsSlice'

const server = (overrides: Partial<MCPServerConfig> = {}): MCPServerConfig => ({
  name: 'remote',
  description: '',
  enabled: true,
  transport: 'http',
  action_set: 'mcp_remote',
  env: {},
  ...overrides,
})

describe('envKeysToSave', () => {
  it('saves only keys the user typed a value for', () => {
    expect(envKeysToSave(['A', 'B', 'C'], { A: 'new', B: '', C: undefined })).toEqual(['A'])
  })

  it('never turns an untouched field into an empty value', () => {
    // The old editor compared against stored values; with write-only
    // values every untouched field is '' and must be left alone.
    expect(envKeysToSave(['TOKEN'], { TOKEN: '' })).toEqual([])
  })

  it('ignores non-text form values', () => {
    expect(envKeysToSave(['A'], { A: true })).toEqual([])
  })
})

describe('needsConfig', () => {
  it('uses the backend flag when present', () => {
    expect(needsConfig(server({ needs_config: true, env: { A: true } }))).toBe(true)
    expect(needsConfig(server({ needs_config: false, env: { A: false } }))).toBe(false)
  })

  it('follows only the backend flag, which also covers header references', () => {
    // The flag is always sent; an unset env key alone does not decide.
    expect(needsConfig(server({ needs_config: false, env: { A: true, B: false } }))).toBe(false)
    expect(needsConfig(server({ needs_config: true, env: {} }))).toBe(true)
    expect(needsConfig(server({ env: { A: false } }))).toBe(false)
  })
})

describe('envFormKeys', () => {
  it('lists env keys and marks the ones with a stored value', () => {
    expect(envFormKeys(server({ env: { A: true, B: false } }))).toEqual({ keys: ['A', 'B'], setKeys: ['A'], blankHeaders: [] })
  })

  it('adds keys only a header references, so "needs setup" can be fixed here', () => {
    // Authorization: Bearer ${TOKEN} with no TOKEN entry in env.
    const s = server({ env: {}, missing_env: ['TOKEN'], needs_config: true })
    expect(envFormKeys(s)).toEqual({ keys: ['TOKEN'], setKeys: [], blankHeaders: [] })
  })

  it('does not repeat a key that env already lists', () => {
    const s = server({ env: { TOKEN: false }, missing_env: ['TOKEN'] })
    expect(envFormKeys(s)).toEqual({ keys: ['TOKEN'], setKeys: [], blankHeaders: [] })
  })

  it('reports headers with no value, which this tab cannot set', () => {
    // A profile bundle import blanks a literal header: no env key to fill.
    const s = server({ env: {}, blank_headers: ['Authorization'], needs_config: true })
    expect(envFormKeys(s)).toEqual({ keys: [], setKeys: [], blankHeaders: ['Authorization'] })
  })
})

describe('noticeLines', () => {
  const text = 'Create an OAuth app at the provider, then add MCP_OAUTH_CLIENT_ID to the environment variables.'

  it('shows all of what the user has to do', () => {
    const lines = noticeLines({ text, tone: 'error' }, 40, 5)
    expect(lines.length).toBeGreaterThan(1)
    expect(lines.every(line => line.length < 40)).toBe(true)
    expect(lines.join(' ').replace(/\s+/g, ' ')).toContain('MCP_OAUTH_CLIENT_ID to the environment variables.')
  })

  it('stays within its lines, and takes none without a text', () => {
    expect(noticeLines({ text, tone: 'error' }, 20, 2)).toHaveLength(2)
    expect(noticeLines({ text: '', tone: 'error' }, 40, 5)).toEqual([])
    expect(noticeLines(null, 40, 5)).toEqual([])
  })
})
