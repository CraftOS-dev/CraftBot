import { useCallback, useEffect, useRef, useState } from 'react'
import { useAppSelector } from '../../store/hooks'
import { frameworkRequest } from './frameworkApi'

interface PhoneAppView {
  /** The app's address for this phone; null while it is not open to phones. */
  url: string | null
  /** refused: this browser keeps no cookie for an app inside CraftBot's page. */
  status: 'checking' | 'closed' | 'opening' | 'open' | 'failed' | 'refused'
}

/**
 * An app of the computer on this phone. The app's own address leads nowhere
 * here, so CraftBot opens one for it when the person asks (app/phone/apps.py).
 * It then stays open for all their phones until CraftBot stops.
 */
export function usePhoneAppView(path: string, appId: string, wanted: boolean) {
  const connected = useAppSelector(state => state.connection.connected)
  const [view, setView] = useState<PhoneAppView>({ url: null, status: 'checking' })
  const turn = useRef(0)

  const ask = useCallback((open: boolean) => {
    const mine = ++turn.current
    const settle = (next: PhoneAppView) => { if (mine === turn.current) setView(next) }
    // Asking again, as after a lost connection, leaves an open app as it is.
    setView(now => open ? { url: null, status: 'opening' } : now.url || now.status === 'opening' ? now : { url: null, status: 'checking' })
    frameworkRequest<{ url: string | null }>({ operation: 'phone_view', path, appId, open }, 180_000).then(
      ({ url }) => settle({ url, status: url ? 'open' : 'closed' }),
      () => settle({ url: null, status: open ? 'failed' : 'closed' }),
    )
  }, [path, appId])

  useEffect(() => {
    if (!wanted || !connected) return
    ask(false)
    return () => { turn.current++ }
  }, [wanted, connected, ask])

  const { url } = view
  useEffect(() => {
    if (!url) return
    const { origin } = new URL(url)
    const onMessage = (event: MessageEvent) => {
      if (event.origin === origin && event.data?.type === 'craftbot-app-refused') setView({ url, status: 'refused' })
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [url])

  return { ...view, open: () => ask(true), check: () => ask(false) }
}
