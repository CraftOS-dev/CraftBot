/**
 * Settings > MCP env editing, without the UI (#185).
 *
 * Env editing is write-only: the backend sends only which env keys are set,
 * never their values, so the form starts empty and an empty field means
 * "keep the stored value", never "set it to ''".
 */
import type { MCPServerConfig } from '../../../../browser/frontend/src/store/slices/mcpSettingsSlice'
import { initialEnvKeys } from '../../../../browser/frontend/src/pages/Settings/mcpServerForm'

/** The backend says whether a server still needs values: it always sends
 * `needs_config` (env and header references), and ships with this client. */
export function needsConfig(server: MCPServerConfig): boolean {
  return server.needs_config === true
}

/** The env fields to edit: the server's env keys, then each key it still
 * needs that env does not list (`${TOKEN}` in a header). `setKeys` have a
 * stored value. `blankHeaders` are headers with no value (a profile bundle
 * blanks literal ones): they also make a server need setup, but this tab
 * edits env only, so it says how to set them (/mcp header). */
export function envFormKeys(server: MCPServerConfig): {
  keys: string[]
  setKeys: string[]
  blankHeaders: string[]
} {
  const entries = initialEnvKeys(server)
  return {
    keys: entries.map(([key]) => key),
    setKeys: entries.filter(([, isSet]) => isSet).map(([key]) => key),
    blankHeaders: server.blank_headers ?? [],
  }
}

/** Env keys to save: those the user typed a value for. Stored values never
 * reach this client, so an empty field means "keep what is stored". */
export function envKeysToSave(keys: string[], values: Record<string, unknown>): string[] {
  return keys.filter(key => typeof values[key] === 'string' && values[key] !== '')
}
