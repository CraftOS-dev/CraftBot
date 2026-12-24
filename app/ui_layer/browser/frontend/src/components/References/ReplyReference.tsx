import { Reply } from 'lucide-react'
import styles from './References.module.css'

// Enough text to fill the one line at any bubble width.
const PREVIEW_LENGTH = 240

/** A quoted message as one run of plain text: its lines joined, without the
 *  Markdown marks that would show as stray symbols. */
function previewOf(content: string): string {
  return content
    .split('\n')
    .map(line => line.replace(/^\s*(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)/, '').trim())
    .filter(line => line !== '')
    .join(' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/\*\*|~~|`/g, '')
    .slice(0, PREVIEW_LENGTH)
}

interface ReplyReferenceProps {
  /** The message replied to, as Markdown. */
  content: string
  /** Brings the message replied to into view. */
  onOpen?: () => void
}

/** The message a user message replied to, shown inside that message's
 *  bubble as one line of it. Clicking it goes to the message itself. */
export function ReplyReference({ content, onOpen }: ReplyReferenceProps) {
  const preview = previewOf(content)
  return (
    <button type="button" className={`${styles.inMessage} ${styles.inMessageReply}`} title={preview} onClick={onOpen}>
      <Reply size={13} className={styles.inMessageIcon} aria-hidden="true" />
      <span className={styles.inMessagePreview}>{preview}</span>
    </button>
  )
}
