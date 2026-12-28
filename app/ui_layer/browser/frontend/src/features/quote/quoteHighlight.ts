/**
 * Keeps the quoted passage highlighted while its comment is written: the
 * page's own selection is lost once focus moves into the comment box. Uses
 * the CSS Custom Highlight API (Chromium 105+, Safari and WKWebView 17.2+,
 * Firefox 140+); where it is missing, nothing is highlighted and all else
 * works. Styled by `::highlight(craftbot-quote)` in CommentPopover.module.css.
 */

const NAME = 'craftbot-quote'

/** Highlights `range`; the returned function removes the highlight. */
export function highlightQuote(range: Range): () => void {
  if (typeof CSS === 'undefined' || !CSS.highlights || typeof Highlight === 'undefined') return () => {}
  CSS.highlights.set(NAME, new Highlight(range))
  return () => {
    CSS.highlights.delete(NAME)
  }
}
