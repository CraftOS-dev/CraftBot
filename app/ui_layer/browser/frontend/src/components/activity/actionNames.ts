// Shared helpers for action display: the compact timeline rows
// (ActivityBlocks.tsx), the chat view and the agent status line.

/** Normalize an incoming action name (which may arrive snake_case, with
 *  spaces, or with dashes from skill metadata) into its canonical form. */
export function normalizeActionName(name: string): string {
  return name.toLowerCase().replace(/[\s-]+/g, '_')
}

// ─────────────────────────────────────────────────────────────────────
// update_todos payload extraction (the timeline row's "N/M done" preview
// and the terminal's todo list)
// ─────────────────────────────────────────────────────────────────────

export interface TodoEntry { content: string; status: string }

export function extractTodos(inputObj: Record<string, unknown> | null): TodoEntry[] | null {
  if (!inputObj) return null
  const raw = inputObj.todos
  let items: unknown[] | null = null
  if (Array.isArray(raw)) items = raw
  else if (typeof raw === 'string') {
    try {
      const norm = raw
        .replace(/\bTrue\b/g, 'true')
        .replace(/\bFalse\b/g, 'false')
        .replace(/\bNone\b/g, 'null')
        .replace(/'/g, '"')
      const parsed = JSON.parse(norm)
      if (Array.isArray(parsed)) items = parsed
    } catch { /* fall through */ }
  }
  if (!items) return null
  const todos: TodoEntry[] = []
  for (const it of items) {
    if (it && typeof it === 'object') {
      const obj = it as Record<string, unknown>
      if (typeof obj.content === 'string' && typeof obj.status === 'string') {
        todos.push({ content: obj.content, status: obj.status })
      }
    }
  }
  return todos.length > 0 ? todos : null
}
