import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { readQuotableSelection, type QuotableSelection } from './quotableSelection'

/**
 * The quotable text selected inside `root`, or null. Follows the page's one
 * selection through the standard events every engine fires, so mouse, pen,
 * touch and keyboard selections all work:
 *
 * - a pointer drag shows nothing until the pointer is released (or the
 *   system takes the touch over, as a long-press does on touch screens);
 * - keyboard selection (Shift+arrows, select all) and touch-handle
 *   adjustments show as soon as the selection changes;
 * - scrolling or resizing moves it with the text; Escape or `dismiss` hides
 *   it until the selection changes again.
 *
 * A press inside `popover` (the button showing it) is ignored, so pressing
 * the button never hides it.
 */
export function useQuotableSelection(
  root: RefObject<Element>,
  popover: RefObject<Element>,
): { selection: QuotableSelection | null; dismiss: () => void } {
  const [selection, setSelection] = useState<QuotableSelection | null>(null)
  // Mirrors `selection !== null` for the listeners, which outlive renders.
  const shown = useRef(false)
  const show = useCallback((next: QuotableSelection | null) => {
    shown.current = next !== null
    setSelection(next)
  }, [])
  const dismiss = useCallback(() => show(null), [show])

  useEffect(() => {
    let dragging = false
    let frame = 0
    // One read per frame: selectionchange fires on every keystroke and drag step.
    const read = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const container = root.current
        show(container && !dragging ? readQuotableSelection(document.getSelection(), container) : null)
      })
    }
    // Only a shown selection follows the text, so a dismissed one stays hidden.
    const follow = () => {
      if (shown.current) read()
    }
    const onPointerDown = (event: PointerEvent) => {
      if (event.button !== 0 || popover.current?.contains(event.target as Node)) return
      dragging = true
      show(null)
    }
    const onPointerUp = () => {
      if (!dragging) return
      dragging = false
      read()
    }
    const onSelectionChange = () => {
      if (!dragging) read()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && shown.current) show(null)
    }

    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('pointerup', onPointerUp, true)
    document.addEventListener('pointercancel', onPointerUp, true)
    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('keydown', onKeyDown)
    // Capture: scroll does not bubble, and the messages scroll in their own box.
    document.addEventListener('scroll', follow, true)
    window.addEventListener('resize', follow)
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('pointerup', onPointerUp, true)
      document.removeEventListener('pointercancel', onPointerUp, true)
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('scroll', follow, true)
      window.removeEventListener('resize', follow)
    }
  }, [root, popover, show])

  return { selection, dismiss }
}
