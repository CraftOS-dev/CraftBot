/** A message as one line of plain words: its markdown marks and the message it
 *  replied to left out. */
export function previewText(content: string): string {
  return content
    .split('[REPLYING TO PREVIOUS AGENT MESSAGE]:')[0]
    .replace(/```[^\n]*\n?/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*(?:#{1,6}|>|[-*+]|\d+\.)\s+/gm, '')
    .replace(/\*\*|__|~~|`/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}
