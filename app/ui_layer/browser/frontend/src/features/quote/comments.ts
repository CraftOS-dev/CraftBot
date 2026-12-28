import type { ChatComment } from '../../store/uiState'

/**
 * The message as sent: the user's own text first, then each comment under
 * its passage, quoted in markdown. The agent reads exactly what the user's
 * bubble shows, and nothing in the wire format or the backend changes.
 *
 *     Please tighten the plan.
 *
 *     > Day one starts at Fushimi Inari
 *
 *     Too early for us.
 */
export function withComments(message: string, comments: readonly ChatComment[]): string {
  const blocks = comments.map(({ quote, comment }) => `${blockquote(quote)}\n\n${comment}`)
  return [message.trim(), ...blocks].filter(Boolean).join('\n\n')
}

/** Every line quoted, blank ones too, so a passage of several paragraphs
 *  stays one quote. */
const blockquote = (text: string) => text.split('\n').map(line => (line ? `> ${line}` : '>')).join('\n')
