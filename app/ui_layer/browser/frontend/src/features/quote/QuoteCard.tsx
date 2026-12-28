import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import styles from './QuoteCard.module.css'

interface QuoteCardProps {
  /** The quoted text. */
  text: string
  /** The user's comment on it, shown under the quote. */
  comment?: string
  onRemove: () => void
}

/**
 * A quote waiting to be sent, with a remove button: Reply's message above
 * the input, or a passage with the user's comment in the comments list.
 */
export function QuoteCard({ text, comment, onRemove }: QuoteCardProps) {
  const { t } = useTranslation('chat')
  const remove = comment === undefined ? t('quote.remove') : t('quote.removeComment')
  return (
    <div className={styles.card} role="group" aria-label={comment === undefined ? t('quote.label') : t('quote.commentItem')}>
      <div className={styles.body}>
        <p className={`${styles.text} ${comment === undefined ? '' : styles.oneLine}`} title={text}>{text}</p>
        {comment !== undefined && <p className={styles.comment} title={comment}>{comment}</p>}
      </div>
      <button type="button" className={styles.remove} onClick={onRemove} aria-label={remove} title={remove}>
        <X size={14} />
      </button>
    </div>
  )
}
