import { useCallback, useState, type RefObject } from 'react'
import type { QuotableSelection } from './quotableSelection'
import { QuoteSelectionButton } from './QuoteSelectionButton'
import { CommentPopover } from './CommentPopover'

interface SelectionCommentProps {
  /** The chat's scrolling timeline: where text may be selected and where
   *  the pill and the card show. */
  root: RefObject<HTMLElement>
  /** Called when the user adds a comment on a selected passage. */
  onAdd: (quote: string, comment: string) => void
}

/**
 * Comment on selected message text, as in Codex: selecting shows the
 * "Add to chat" pill; pressing it opens the comment card for that passage.
 */
export function SelectionComment({ root, onAdd }: SelectionCommentProps) {
  const [quote, setQuote] = useState<QuotableSelection | null>(null)
  const close = useCallback(() => setQuote(null), [])

  return (
    <>
      <QuoteSelectionButton root={root} onQuote={setQuote} hidden={quote !== null} />
      {quote && (
        <CommentPopover
          quote={quote}
          area={root}
          onCancel={close}
          onAdd={comment => {
            onAdd(quote.text, comment)
            close()
          }}
        />
      )}
    </>
  )
}
