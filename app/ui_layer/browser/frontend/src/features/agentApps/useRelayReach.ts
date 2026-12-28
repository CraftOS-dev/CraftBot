import { useEffect, useState } from 'react'
import { frameUrl } from './frameHost'

const reached = new Set<string>()

/**
 * Whether this browser can reach CraftBot's relay at `viewUrl`: null while
 * that is being found out. The relay listens beside CraftBot, on a port that
 * a container or an SSH tunnel may not pass on. An app connected by URL is
 * then framed at its own address, which the browser reaches by itself.
 */
export function useRelayReach(viewUrl: string | null | undefined, attempt: number): boolean | null {
  const url = viewUrl ? frameUrl(viewUrl) : null
  const [result, setResult] = useState<{ url: string; ok: boolean } | null>(null)
  useEffect(() => {
    if (!url || reached.has(url)) return
    let active = true
    setResult(null)
    const settle = (ok: boolean) => {
      if (ok) reached.add(url)
      if (active) setResult({ url, ok })
    }
    // Only whether anything answers matters, so the answer may stay opaque.
    fetch(new URL('/__craftbot/view.js', url), { mode: 'no-cors', cache: 'no-store', signal: AbortSignal.timeout(4000) })
      .then(() => settle(true), () => settle(false))
    return () => { active = false }
  }, [url, attempt])
  if (!url || reached.has(url)) return true
  return result?.url === url ? result.ok : null
}
