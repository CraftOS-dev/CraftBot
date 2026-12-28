/**
 * Whether the return key starts a new line in a message instead of sending it:
 * on a narrow screen, and wherever a finger types. Such a keyboard has no
 * Shift+Enter, so there only the send button sends.
 */
export const returnStartsLine = (): boolean =>
  window.innerWidth <= 768 || window.matchMedia('(pointer: coarse)').matches
