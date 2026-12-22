import { memo, type ReactElement } from 'react'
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

// Links open in a new tab, so following one never replaces the CraftBot tab.
// An in-page "#" anchor stays in place.
const components: Components = {
  a: ({ node: _node, href, ...props }) => (
    href && !href.startsWith('#')
      ? <a {...props} href={href} target="_blank" rel="noopener noreferrer" />
      : <a {...props} href={href} />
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
