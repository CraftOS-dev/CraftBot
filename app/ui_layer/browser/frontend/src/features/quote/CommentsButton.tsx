import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown, MessageSquareQuote } from 'lucide-react'
import type { ChatComment } from '../../store/uiState'
import { QuoteCard } from './QuoteCard'
import styles from './CommentsButton.module.css'

interface CommentsButtonProps {
  comments: readonly ChatComment[]
  onRemove: (index: number) => void
  onClear: () => void
  /** A narrow composer: the icon and the count only. */
  compact?: boolean
}

/**
 * The comments waiting for the next message, as one pill in the input's
 * controls row ("3 comments"), the way Codex counts its notes, so the input
 * never grows with them. It opens their list, each with its passage and a
 * remove button, and Clear all. Hidden while there are none.
 */
export function CommentsButton({ comments, onRemove, onClear, compact = false }: CommentsButtonProps) {
  const { t } = useTranslation('chat')
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const count = comments.length

  useEffect(() => {
    if (!open) return
    const onPointer = (event: PointerEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  // The last comment went (removed or sent): the list closes with the pill.
  useEffect(() => {
    if (count === 0) setOpen(false)
  }, [count])

  if (count === 0) return null
  const label = t('quote.comments', { count })

  return (
    <div className={`${styles.wrap}${compact ? ` ${styles.compact}` : ''}`} ref={wrapRef}>
      <button
        type="button"
        className={styles.button}
        onClick={() => setOpen(value => !value)}
        title={label}
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <MessageSquareQuote size={14} />
        <span>{compact ? count : label}</span>
        <ChevronDown size={12} className={styles.chevron} />
      </button>
      {open && (
        <div className={styles.menu} role="dialog" aria-label={t('quote.commentsLabel')}>
          <div className={styles.header}>
            <span>{t('quote.commentsLabel')}</span>
            <button type="button" className={styles.clear} onClick={onClear}>
              {t('quote.clearAll')}
            </button>
          </div>
          <ul className={styles.list}>
            {comments.map((item, index) => (
              <li key={`${index}:${item.quote}`}>
                <QuoteCard text={item.quote} comment={item.comment} onRemove={() => onRemove(index)} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
