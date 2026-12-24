/**
 * Reading a quotable selection out of the page. Plain DOM, no React, so it
 * behaves the same in every engine CraftBot runs in: Chromium (browsers,
 * WebView2 on Windows), WebKit (Safari, WKWebView on macOS, WebKitGTK on
 * Linux) and Gecko.
 *
 * A chat bubble opts in by spreading `quoteSourceProps` on its text element.
 * A selection is quotable when its text lies inside ONE such element, so a
 * quote always has exactly one source message.
 */

const SOURCE_ATTRIBUTE = 'data-quote-source'

/** Spread onto the element whose text may be quoted. */
export const quoteSourceProps = { [SOURCE_ATTRIBUTE]: '' } as const

/** Where a selected passage sits on screen, in viewport coordinates. */
export interface SelectionGeometry {
  /** Its first line: the "Add to chat" pill centers above it. */
  firstLine: DOMRect
  /** Its last line: the comment box opens below its end. */
  lastLine: DOMRect
  /** The whole passage. */
  bounds: DOMRect
}

export interface QuotableSelection extends SelectionGeometry {
  /** The selected text as the user sees it (line breaks kept), trimmed. */
  text: string
  /** The passage inside its message. Unlike the page's selection it lasts
   *  while focus moves elsewhere, so the comment box can follow it. */
  range: Range
}

/**
 * The selection's quotable text and geometry, or null when nothing quotable
 * is selected: a collapsed selection, one outside `root`, or one spanning
 * more than one source.
 */
export function readQuotableSelection(selection: Selection | null, root: Element): QuotableSelection | null {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null
  const ranges = Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i))
  const source = sourceOf(ranges[0].startContainer) ?? sourceOf(ranges[ranges.length - 1].endContainer)
  if (!source || !root.contains(source)) return null
  const inside: Range[] = []
  for (const range of ranges) {
    const part = clampToSource(range, source)
    if (!part) return null
    inside.push(part)
  }
  const range = document.createRange()
  range.setStart(inside[0].startContainer, inside[0].startOffset)
  range.setEnd(inside[inside.length - 1].endContainer, inside[inside.length - 1].endOffset)
  // Selection.toString(), not Range.toString(): only the former follows
  // layout, keeping the line breaks between paragraphs, list items and rows.
  const text = selection.toString().trim()
  const geometry = measure(range)
  return text && geometry ? { text, range, ...geometry } : null
}

/**
 * Where `range` sits on screen now, or null when it has no box: its message
 * scrolled far enough away to leave the page.
 */
export function measure(range: Range): SelectionGeometry | null {
  // Skip the empty rectangles engines can report at line ends.
  const rects = Array.from(range.getClientRects()).filter(r => r.width > 0 && r.height > 0)
  if (rects.length === 0) return null
  const lineOf = (rect: DOMRect) => union(rects.filter(r => r.top < rect.bottom && r.bottom > rect.top))
  return {
    firstLine: lineOf(rects[0]),
    lastLine: lineOf(rects[rects.length - 1]),
    bounds: union(rects),
  }
}

function sourceOf(node: Node): Element | null {
  const element = node instanceof Element ? node : node.parentElement
  return element?.closest(`[${SOURCE_ATTRIBUTE}]`) ?? null
}

/**
 * The part of the range inside `source`, or null when the range also holds
 * text outside it. An edge just outside that adds no text still counts: a
 * triple-click selects a paragraph up to the start of the next block, which
 * may sit in the next message.
 */
function clampToSource(range: Range, source: Element): Range | null {
  const inside = document.createRange()
  inside.selectNodeContents(source)
  if (range.compareBoundaryPoints(Range.START_TO_START, inside) > 0) inside.setStart(range.startContainer, range.startOffset)
  if (range.compareBoundaryPoints(Range.END_TO_END, inside) < 0) inside.setEnd(range.endContainer, range.endOffset)
  return visibleText(range) === visibleText(inside) ? inside : null
}

const visibleText = (range: Range) => range.toString().replace(/\s+/g, '')

function union(rects: DOMRect[]): DOMRect {
  const left = Math.min(...rects.map(r => r.left))
  const top = Math.min(...rects.map(r => r.top))
  const right = Math.max(...rects.map(r => r.right))
  const bottom = Math.max(...rects.map(r => r.bottom))
  return new DOMRect(left, top, right - left, bottom - top)
}
