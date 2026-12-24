/**
 * A tiny row model for screens that lay text out themselves (the memory
 * detail pane, the workspace): a row is a list of styled segments, measured
 * and cut in cells (text/width.ts), never in string length.
 */
import { truncate, width } from '../text/width'

export interface Seg {
  text: string
  color?: string
  bold?: boolean
  inverse?: boolean
}

export type Row = Seg[]

export function seg(text: string, color?: string, bold?: boolean): Seg {
  return { text, color, bold }
}

export function rowText(row: Row): string {
  return row.map(s => s.text).join('')
}

export function rowWidth(row: Row): number {
  return width(rowText(row))
}

/** Cut a row to `max` cells (an ellipsis where it is cut) and pad it to exactly `max`. */
export function fitRow(row: Row, max: number): Row {
  if (max <= 0) return []
  const out: Row = []
  let used = 0
  for (let i = 0; i < row.length; i++) {
    const s = row[i]
    const w = width(s.text)
    if (used + w <= max) {
      out.push(s)
      used += w
      continue
    }
    const room = max - used
    if (room > 0) {
      const text = truncate(s.text, room)
      out.push({ ...s, text })
      used += width(text)
    }
    break
  }
  if (used < max) out.push({ text: ' '.repeat(max - used) })
  return out
}
