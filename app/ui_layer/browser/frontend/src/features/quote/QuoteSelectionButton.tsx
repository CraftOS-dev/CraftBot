import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import type { QuotableSelection } from './quotableSelection'
import { useQuotableSelection } from './useQuotableSelection'
import { inView, placeBeside, type Placement } from './placement'
import styles from './QuoteSelectionButton.module.css'

interface QuoteSelectionButtonProps {
  /** Where quotable text may be selected, and where the button may show:
   *  the chat's scrolling timeline. */
  root: RefObject<HTMLElement>
  /** Called with the selection when the user presses the button. */
  onQuote: (selection: QuotableSelection) => void
  /** Hides the pill but keeps following the selection, so a drag that
   *  starts while it is hidden still shows it only on release. */
  hidden?: boolean
}

/**
 * The "Add to chat" pill that floats above selected message text, centered
 * on its first line as in Codex. Portalled to <body> and placed in viewport
 * coordinates, so no scroll box clips it and browser zoom never offsets it.
 */
export function QuoteSelectionButton({ root, onQuote, hidden = false }: QuoteSelectionButtonProps) {
  const { t } = useTranslation('chat')
  const buttonRef = useRef<HTMLButtonElement>(null)
  const { selection, dismiss } = useQuotableSelection(root, buttonRef)
  const [position, setPosition] = useState<Placement | null>(null)

  // First pass renders the button hidden to measure it; this places it
  // before paint. Hidden while the whole selection is scrolled out of view.
  useLayoutEffect(() => {
    const button = buttonRef.current
    const area = root.current?.getBoundingClientRect()
    setPosition(selection && !hidden && button && area && inView(selection, area)
      ? placeBeside(selection, area, button.getBoundingClientRect(), 'above', selection.firstLine.left + selection.firstLine.width / 2)
      : null)
  }, [selection, hidden, root])

  if (!selection || hidden) return null

  const quote = () => {
    onQuote(selection)
    dismiss()
    document.getSelection()?.removeAllRanges()
  }

  return createPortal(
    <button
      ref={buttonRef}
      type="button"
      className={styles.button}
      style={position ?? { top: 0, left: 0, visibility: 'hidden' }}
      // Pressing the pill must leave the page's selection and focus alone.
      // Chromium and WebKit already do for a button (both tested); this
      // holds it in every engine.
      onMouseDown={event => event.preventDefault()}
      onClick={quote}
    >
      {t('quote.add')}
    </button>,
    document.body,
  )
}
