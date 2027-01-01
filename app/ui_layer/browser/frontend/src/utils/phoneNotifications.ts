import { phoneId } from './connection'

const DECLINED = 'craftbot.phone.declined' // set by the page that asks (app/phone/pages.py)

/**
 * The app on a phone's home screen needs a permission of its own to notify.
 * Android gives a new app none, and ends the one that the browser's page had,
 * so the app asks again: at its start, or when Android tells it a moment
 * later. Also when the user allowed it later in the phone's settings: the
 * page then connects the notifications. "Not now" is asked about only once.
 */
export async function keepPhoneNotified(): Promise<void> {
  const isApp = window.matchMedia('(display-mode: standalone)').matches
  if (!phoneId || !isApp || !('serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window)) return

  const check = async () => {
    const permission = Notification.permission
    if (permission === 'denied' || localStorage.getItem(DECLINED) === permission) return
    const worker = await navigator.serviceWorker.ready
    if (permission === 'granted' && await worker.pushManager.getSubscription()) return
    window.location.replace(`/phone/welcome?to=${encodeURIComponent(window.location.pathname)}`)
  }

  void navigator.permissions.query({ name: 'notifications' })
    .then(status => status.addEventListener('change', () => void check()))
  await check()
}
