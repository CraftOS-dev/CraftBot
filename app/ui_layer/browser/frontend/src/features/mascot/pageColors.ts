import { isOriginal, mascotIcon, mascotStyleSheet, readMascotColors, type MascotColors } from '@mascot/mascotColors'

// The mascot's colors on this page. They are set before the first paint, so
// the mascot on the loading screen already has them.

const CACHE = 'craftbot.mascotColors'

/** What the page knows before the backend answers: the colors its server put
 *  into it (app/instance.py). The Vite dev server puts none, so there it is
 *  what this browser saw last. */
export function startColors(): MascotColors {
  const page = window.__CRAFTBOT__
  if (page && 'mascotColors' in page) return readMascotColors(page.mascotColors)
  try { return readMascotColors(JSON.parse(localStorage.getItem(CACHE) || 'null')) } catch { return readMascotColors(null) }
}

/** Give every mascot on the page, and the browser tab, these colors. */
export function applyMascotColors(colors: MascotColors): void {
  let sheet = document.getElementById('mascot-colors')
  if (!sheet) {
    sheet = document.createElement('style')
    sheet.id = 'mascot-colors'
    document.head.appendChild(sheet)
  }
  sheet.textContent = mascotStyleSheet(colors)

  const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (icon) {
    icon.dataset.original ??= icon.href
    icon.type = isOriginal(colors) ? 'image/png' : 'image/svg+xml'
    icon.href = isOriginal(colors) ? icon.dataset.original : mascotIcon(colors)
  }
  try { localStorage.setItem(CACHE, JSON.stringify(colors)) } catch { /* only the dev server's start needs it */ }
}
