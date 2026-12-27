import { memo, type ReactElement } from 'react'
import type { Element, ElementContent } from 'hast'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkBreaks from 'remark-breaks'
import { remarkAutolinkUrlBoundary } from './remarkAutolinkUrlBoundary'
import styles from './MarkdownContent.module.css'

interface MarkdownContentProps {
  content: string
  className?: string
  /** The text is still being written: it changes with every update, so its
   *  rendering is not worth keeping. */
  streaming?: boolean
}

// A table cell with this many characters or fewer stays on one line, so a
// short column ("Time", "0-5s") is never squeezed until its words break.
const SHORT_CELL = 16

/** All the text in a table cell, including text inside bold, code and links. */
function cellText(node: Element | ElementContent | undefined): string {
  if (!node) return ''
  if (node.type === 'text') return node.value
  return 'children' in node ? node.children.map(cellText).join('') : ''
}

const isShortCell = (node: Element | undefined) => Array.from(cellText(node).trim()).length <= SHORT_CELL
const classes = (...names: (string | false | undefined)[]) => names.filter(Boolean).join(' ') || undefined

// Links open in a new tab, so following one never replaces the CraftBot tab.
// An in-page "#" anchor stays in place. A table scrolls sideways when it is
// wider than the message instead of squeezing its columns.
const components: Components = {
  a: ({ node: _node, href, ...props }) => (
    href && !href.startsWith('#')
      ? <a {...props} href={href} target="_blank" rel="noopener noreferrer" />
      : <a {...props} href={href} />
  ),
  table: ({ node: _node, ...props }) => (
    <div className={styles.tableScroll}><table {...props} /></div>
  ),
  th: ({ node, className, ...props }) => (
    <th {...props} className={classes(className, isShortCell(node) && styles.shortCell)} />
  ),
  td: ({ node, className, ...props }) => (
    <td {...props} className={classes(className, isShortCell(node) ? styles.shortCell : styles.longCell)} />
  ),
}

const remarkPlugins = [remarkGfm, remarkAutolinkUrlBoundary, remarkBreaks]

// Parsing Markdown is the costly part of mounting a message, and the chat
// timeline mounts the same messages over and over: its list is virtualized,
// and switching chats mounts every row again. The same text always renders
// to the same elements, so the most recently used ones are kept.
const KEPT_RENDERINGS = 300
const renderings = new Map<string, ReactElement>()

/** The elements `content` renders to. `keep` is false for text that is still
 *  being written. (react-markdown's component is a plain synchronous
 *  function with no hooks, so it can be called outside a render.) */
function renderMarkdown(content: string, keep = true): ReactElement {
  const known = renderings.get(content)
  if (known) {
    // Most recently used last.
    renderings.delete(content)
    renderings.set(content, known)
    return known
  }
  const rendering = ReactMarkdown({ children: content, remarkPlugins, components })
  if (keep) {
    renderings.set(content, rendering)
    if (renderings.size > KEPT_RENDERINGS) renderings.delete(renderings.keys().next().value as string)
  }
  return rendering
}

export const MarkdownContent = memo(function MarkdownContent({
  content, className = '', streaming = false,
}: MarkdownContentProps) {
  return (
    <div className={`${styles.markdown} ${className}`}>
      {renderMarkdown(content, !streaming)}
    </div>
  )
})
