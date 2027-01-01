import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { ArrowUp } from 'lucide-react'
import { measure, type QuotableSelection } from './quotableSelection'
import { placeBeside, type Placement } from './placement'
import { highlightQuote } from './quoteHighlight'
import { returnStartsLine } from '../../utils/returnKey'
import styles from './CommentPopover.module.css'

interface CommentPopoverProps {
  /** The passage being commented on. */
  quote: QuotableSelection
  /** The chat's scrolling timeline: the card stays inside it. */
  area: RefObject<HTMLElement>
  /** Called with the comment when the user adds it. */
  onAdd: (comment: string) => void
  onCancel: () => void
}

/**
 * The comment card that opens from "Add to chat", as in Codex: below the end
 * of the passage, which stays highlighted while the card is open. Enter adds
 * the comment to the message being written (it does not send it),
 * Shift+Enter adds a line, Escape cancels. A click outside closes an empty
 * card and leaves one with a comment open, so a draft is never lost.
 */
export function CommentPopover({ quote, area, onAdd, onCancel }: CommentPopoverProps) {
  const { t } = useTranslation(['chat', 'common'])
  const cardRef = useRef<HTMLFormElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const [comment, setComment] = useState('')
  const [position, setPosition] = useState<Placement | null>(null)
  const empty = comment.trim() === ''

  useEffect(() => highlightQuote(quote.range), [quote.range])

  // Follows the passage while the messages scroll or the window resizes. If
  // the passage leaves the page (its message scrolled far away), the card
  // stays where it last was.
  useLayoutEffect(() => {
    const place = () => {
      const card = cardRef.current?.getBoundingClientRect()
      const box = area.current?.getBoundingClientRect()
      const passage = measure(quote.range)
      if (card && box && passage) setPosition(placeBeside(passage, box, card, 'below', passage.lastLine.right))
    }
    place()
    document.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => {
      document.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
    }
  }, [quote.range, area])

  // Focus once placed: the first pass is hidden to be measured, and a hidden
  // field cannot take focus (so `autoFocus` would not do).
  const placed = position !== null
  useEffect(() => {
    if (placed) inputRef.current?.focus({ preventScroll: true })
  }, [placed])

  useEffect(() => {
    const closeIfEmpty = (event: PointerEvent) => {
      if (empty && !cardRef.current?.contains(event.target as Node)) onCancel()
    }
    document.addEventListener('pointerdown', closeIfEmpty, true)
    return () => document.removeEventListener('pointerdown', closeIfEmpty, true)
  }, [empty, onCancel])

  const add = () => {
    if (!empty) onAdd(comment.trim())
  }

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Enter' && !event.shiftKey && !returnStartsLine()) {
      event.preventDefault()
      add()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      onCancel()
    }
  }

  return createPortal(
    <form
      ref={cardRef}
      className={styles.card}
      role="dialog"
      aria-label={t('chat:quote.commentLabel')}
      style={position ?? { top: 0, left: 0, visibility: 'hidden' }}
      onSubmit={event => {
        event.preventDefault()
        add()
      }}
    >
      <textarea
        ref={inputRef}
        className={styles.input}
        value={comment}
        onChange={event => setComment(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={t('chat:quote.commentPlaceholder')}
        aria-label={t('chat:quote.commentLabel')}
        rows={2}
      />
      <div className={styles.actions}>
        <button type="button" className={styles.cancel} onClick={onCancel}>
          {t('common:actions.cancel')}
        </button>
        <button
          type="submit"
          className={styles.add}
          disabled={empty}
          aria-label={t('chat:quote.addComment')}
          title={t('chat:quote.addComment')}
        >
          <ArrowUp size={16} />
        </button>
      </div>
    </form>,
    document.body,
  )
}
