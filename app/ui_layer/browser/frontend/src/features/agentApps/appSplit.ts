import { useEffect, useState } from 'react'

// What sits beside an app: its own panel on the app's page, or a session that
// opens with it. Both take one saved size by the limits here, so the app
// stays exactly where it is between them.

/** The narrowest it gets: the composer keeps its normal layout with every
 *  language's placeholder on one line (below ~250px the send button leaves). */
export const BESIDE_MIN_WIDTH = 280
// It can always widen to BESIDE_BASE_MAX_WIDTH. Past that it widens only while
// the app keeps APP_DESKTOP_WIDTH, the width below which apps switch to their
// phone layout. In a narrow window the app still keeps APP_MIN_WIDTH.
const BESIDE_BASE_MAX_WIDTH = 600
const APP_DESKTOP_WIDTH = 768
export const APP_MIN_WIDTH = 320
/** Below the app on a narrow screen: its share of the height. */
export const BESIDE_MIN_SHARE = 0.15
export const BESIDE_MAX_SHARE = 0.85

/** The widest it may be beside the app in a content area this wide. */
export const maxBesideWidth = (contentWidth: number) => Math.max(
  BESIDE_MIN_WIDTH,
  Math.min(Math.max(BESIDE_BASE_MAX_WIDTH, contentWidth - APP_DESKTOP_WIDTH), contentWidth - APP_MIN_WIDTH),
)

const isNarrow = () => typeof window !== 'undefined' && window.innerWidth <= 768

/** A screen too narrow for an app with something beside it: they stack. */
export function useNarrowScreen(): boolean {
  const [narrow, setNarrow] = useState(isNarrow)
  useEffect(() => {
    const onResize = () => setNarrow(isNarrow())
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return narrow
}
