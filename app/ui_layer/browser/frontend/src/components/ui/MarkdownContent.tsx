import { memo } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkBreaks from 'remark-breaks'
import { remarkAutolinkUrlBoundary } from './remarkAutolinkUrlBoundary'
import styles from './MarkdownContent.module.css'

interface MarkdownContentProps {
  content: string
  className?: string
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

export const MarkdownContent = memo(function MarkdownContent({ content, className = '' }: MarkdownContentProps) {
  return (
    <div className={`${styles.markdown} ${className}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkAutolinkUrlBoundary, remarkBreaks]} components={components}>
        {content}
      </ReactMarkdown>
    </div>
  )
})
