/**
 * What the MCP server editor sends, without the UI (#185).
 *
 * Secrets are write-only: a row whose value is stored on the backend and
 * left empty is sent as `value: null` (keep it); typing replaces it; a row
 * that is removed is left out, which deletes it. Validation is the
 * backend's; only what the form itself must decide is checked here.
 */
import type { MCPServerConfig } from '../../store/slices/mcpSettingsSlice'

export type Transport = 'stdio' | 'http' | 'sse' | 'websocket'

export interface FormRow {
  name: string
  value: string
  /** A value is stored on the backend; empty input keeps it. */
  stored: boolean
}

export interface FormInput {
  mode: 'create' | 'edit'
  name: string
  description: string
  transport: Transport
  url: string
  /** Edit mode and the URL left empty: the stored URL is kept. */
  urlKept: boolean
  command: string
  /** One argument per line; empty with saved arguments keeps them, unless
   * `clearArgs`. */
  args: string
  savedArgs: number
  /** The user chose to remove the saved arguments (empty `args` then means
   * none, not "keep"). */
  clearArgs: boolean
  timeout: string
  headers: FormRow[]
  env: FormRow[]
}

export type BuildResult =
  | { form: Record<string, unknown> }
  | { error: 'nameRequired' | 'urlRequired' }
  | { error: 'duplicate'; name: string }

/** The first name used by two rows, or null. */
export const duplicateName = (rows: FormRow[], caseInsensitive: boolean): string | null => {
  const seen = new Set<string>()
  for (const r of rows) {
    const name = r.name.trim()
    if (!name) continue
    const key = caseInsensitive ? name.toLowerCase() : name
    if (seen.has(key)) return name
    seen.add(key)
  }
  return null
}

/** The URL to pre-fill: none when the list shows a redacted one, which is
 * for display only (the stored URL is kept unless replaced). */
export const initialUrl = (server?: MCPServerConfig | null): string =>
  server?.url && !server.url_redacted ? server.url : ''

/** The env rows the editor starts with, as [key, value stored]: the
 * server's env keys, then an empty row for each key it still needs that env
 * does not list (e.g. `${TOKEN}` in a header after Add from JSON). */
export const initialEnvKeys = (server?: MCPServerConfig | null): Array<[string, boolean]> => {
  const env = server?.env ?? {}
  const keys: Array<[string, boolean]> = Object.entries(env)
  for (const key of server?.missing_env ?? []) {
    if (!(key in env)) keys.push([key, false])
  }
  return keys
}

/** The header rows the editor starts with, as [name, value stored, env keys
 * it uses]. A header with no value (a profile bundle blanks literal ones) is
 * not "stored": its row asks for a value instead of offering to keep one. */
export const initialHeaderRows = (
  server?: MCPServerConfig | null,
): Array<[string, boolean, string[]]> => {
  const blank = new Set(server?.blank_headers ?? [])
  return (server?.headers ?? []).map(h => [h.name, !blank.has(h.name), h.uses])
}

const rowsToSend = (rows: FormRow[], field: 'name' | 'key') =>
  rows
    .filter(r => r.name.trim())
    .map(r => ({ [field]: r.name.trim(), value: r.stored && r.value === '' ? null : r.value }))

/** The `mcp_save_server` form, or why it cannot be sent. */
export function buildServerForm(input: FormInput): BuildResult {
  const name = input.name.trim()
  if (!name) return { error: 'nameRequired' }
  const isUrlTransport = input.transport !== 'stdio'
  if (isUrlTransport && !input.url.trim() && !input.urlKept) return { error: 'urlRequired' }
  // A second row for a key would replace the first one's (stored) value.
  // Headers are checked on every transport, since they are always sent.
  const duplicate = duplicateName(input.env, false) ?? duplicateName(input.headers, true)
  if (duplicate) return { error: 'duplicate', name: duplicate }

  const form: Record<string, unknown> = {
    name,
    description: input.description,
    transport: input.transport,
    env: rowsToSend(input.env, 'key'),
    // Sent for every transport: on stdio/sse/websocket the backend keeps
    // them aside, so a header deleted here stays deleted after a switch.
    headers: rowsToSend(input.headers, 'name'),
  }
  if (input.mode === 'create') form.enabled = true
  if (isUrlTransport) {
    form.url = input.url.trim() ? input.url.trim() : null // null keeps the stored URL
  } else {
    form.command = input.command.trim()
    const typed = input.args.split('\n').map(a => a.trim()).filter(Boolean)
    const keep = typed.length === 0 && input.savedArgs > 0 && !input.clearArgs
    form.args = keep ? null : typed // null keeps them
  }
  if (input.transport === 'http') {
    form.timeout = input.timeout.trim() === '' ? null : Number(input.timeout)
  }
  return { form }
}
