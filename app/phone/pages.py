"""The pages a phone sees before CraftBot's own interface: connecting, and
turning on notifications. Plain HTML, so they work before anything is loaded
and on a phone that is not let in yet."""

from __future__ import annotations

import base64
import html
import json
import secrets
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.config import get_ui_language
from app.i18n import tui

ASSETS = Path(__file__).parent / "assets"
ICON_SIZES = (180, 192, 512)

_STYLE = """
:root { color-scheme: light dark; --bg: #fff; --text: #1f1e1b; --soft: #4d4b47;
  --line: rgba(15,15,15,.22); --field: #f3f2ef; --error: #dc2626; }
@media (prefers-color-scheme: dark) { :root { --bg: #191919; --text: #e6e6e4;
  --soft: #9b9a97; --line: rgba(255,255,255,.15); --field: #2f2f2f; --error: #ef4444; } }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; min-height: 100dvh; display: flex; justify-content: center;
  padding: max(48px, 12vh) 24px 32px; background: var(--bg); color: var(--text);
  font: 16px/1.5 Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
main { width: 100%; max-width: 360px; }
img { display: block; width: 56px; height: 56px; border-radius: 12px; margin-bottom: 24px; }
h1 { font-size: 22px; line-height: 1.3; font-weight: 600; margin: 0 0 8px; }
p, li { color: var(--soft); margin: 0 0 24px; overflow-wrap: anywhere; }
ol { margin: 0 0 24px; padding-left: 20px; } li { margin: 0 0 8px; }
input { width: 100%; height: 48px; padding: 0 14px; margin-bottom: 12px; border-radius: 8px;
  border: 1px solid var(--line); background: var(--field); color: var(--text);
  font: 600 20px/1 ui-monospace, Menlo, Consolas, monospace; letter-spacing: .12em; text-transform: uppercase; }
button { width: 100%; height: 48px; margin-bottom: 12px; border-radius: 8px; border: 1px solid var(--line);
  background: transparent; color: var(--text); font: 500 16px/1 inherit; font-family: inherit; cursor: pointer; }
button.main { background: #ff4f18; border-color: #ff4f18; color: #fff; }
button:disabled { opacity: .6; cursor: default; }
[role=alert] { color: var(--error); min-height: 24px; margin: 0; }
[hidden] { display: none !important; }
"""


def head_tags(manifest: bool = True) -> str:
    """What lets a phone keep CraftBot on its home screen. The manifest is
    asked for with the phone's key, which it needs (relay.py)."""
    link = (
        '<link rel="manifest" href="/phone/app.webmanifest" crossorigin="use-credentials">'
        if manifest
        else ""
    )
    return (
        f'{link}<link rel="apple-touch-icon" href="/phone/icon-180.png">'
        '<meta name="apple-mobile-web-app-title" content="CraftBot">'
        '<meta name="apple-mobile-web-app-capable" content="yes">'
        '<meta name="mobile-web-app-capable" content="yes">'
    )


def manifest(key: str) -> Dict[str, Any]:
    """The home screen app. It starts with the phone's key, because an iPhone
    keeps the app's cookies apart from Safari's."""
    icons: List[Dict[str, str]] = [
        {
            "src": f"/phone/icon-{size}.png",
            "sizes": f"{size}x{size}",
            "type": "image/png",
            "purpose": purpose,
        }
        for size, purpose in ((192, "any"), (512, "any"), (512, "maskable"))
    ]
    return {
        "id": "/",
        "name": "CraftBot",
        "short_name": "CraftBot",
        "start_url": f"/phone/enter?k={key}&home=1",
        "scope": "/",
        "display": "standalone",
        "background_color": "#191919",
        "theme_color": "#191919",
        "icons": icons,
    }


def _page(
    title: str, body: str, script: str, data: Dict[str, Any], manifest: bool
) -> Tuple[str, Dict[str, str]]:
    nonce = secrets.token_urlsafe(16)
    # "<" cannot end the script element early from inside a JSON string.
    values = json.dumps(data).replace("<", "\\u003c")
    text = (
        f'<!DOCTYPE html><html lang="{html.escape(get_ui_language())}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f"<title>{html.escape(title)}</title>{head_tags(manifest)}"
        '<link rel="icon" href="/phone/icon-192.png">'
        f'<style nonce="{nonce}">{_STYLE}</style></head><body><main>'
        f'<img src="/phone/icon-180.png" alt="">{body}</main>'
        f'<script nonce="{nonce}">const data = {values};{script}</script></body></html>'
    )
    headers = {
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "img-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        ),
        "Cache-Control": "no-store",
    }
    return text, headers


def _t(key: str) -> str:
    return html.escape(tui(key))


_PAIR_SCRIPT = """
const form = document.querySelector('form'), input = form.code, button = form.querySelector('button'),
  alertBox = document.querySelector('[role=alert]')
form.addEventListener('submit', async event => {
  event.preventDefault()
  button.disabled = true; alertBox.textContent = ''
  try {
    const reply = await fetch('/phone/pair', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: input.value }) })
    if (reply.ok) { location.replace('/phone/welcome'); return }
    alertBox.textContent = reply.status === 403 ? data.wrong : data.failed
  } catch { alertBox.textContent = data.failed }
  button.disabled = false
})
function useScannedCode() {
  const code = decodeURIComponent(location.hash.slice(1))
  if (code) { history.replaceState(null, '', location.pathname); input.value = code; form.requestSubmit() }
  return !!code
}
// The camera may open the address in this tab again, with a new code.
addEventListener('hashchange', useScannedCode)
if (!useScannedCode()) input.focus()
"""


def pair_page() -> Tuple[str, Dict[str, str]]:
    body = (
        f"<h1>{_t('phone_pair_title')}</h1><p>{_t('phone_pair_text')}</p>"
        f'<form><input name="code" maxlength="12" required autocomplete="one-time-code" '
        f'autocapitalize="characters" spellcheck="false" aria-label="{_t("phone_pair_code")}">'
        f'<button class="main">{_t("phone_pair_connect")}</button></form><p role="alert"></p>'
    )
    data = {"wrong": tui("phone_pair_wrong"), "failed": tui("phone_pair_failed")}
    return _page(tui("phone_pair_title"), body, _PAIR_SCRIPT, data, manifest=False)


_WELCOME_SCRIPT = """
const $ = id => document.getElementById(id), query = new URLSearchParams(location.search)
const home = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true
const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
const open = () => location.replace('/')
const show = name => { for (const s of document.querySelectorAll('section')) s.hidden = s.id !== name }
const bytes = text => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
const post = (path, value) => fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })
let install = null
addEventListener('beforeinstallprompt', event => { event.preventDefault(); install = event; $('install').hidden = false })

async function subscribe() {
  await navigator.serviceWorker.register('/phone/sw.js', { scope: '/' })
  const worker = await navigator.serviceWorker.ready
  const options = { userVisibleOnly: true, applicationServerKey: bytes(data.key) }
  let subscription
  try { subscription = await worker.pushManager.subscribe(options) }
  catch (error) {
    // One made for another sender key stands in the way.
    const old = await worker.pushManager.getSubscription()
    if (!old) throw error
    await old.unsubscribe()
    subscription = await worker.pushManager.subscribe(options)
  }
  const reply = await post('/phone/subscription', subscription.toJSON())
  if (!reply.ok) throw new Error('HTTP ' + reply.status)
}
async function turnOn() {
  $('on').disabled = true; $('problem').textContent = ''
  try {
    if (await Notification.requestPermission() === 'granted') { await subscribe(); show('done') }
    else show(Notification.permission === 'denied' ? 'blocked' : 'ask')
  } catch (error) { console.error(error); $('problem').textContent = data.failed }
  $('on').disabled = false
}
$('on').onclick = turnOn
$('test').onclick = () => post('/phone/test', {})
$('install').onclick = async () => { $('install').hidden = true; await install.prompt() }
for (const button of document.querySelectorAll('.open')) button.onclick = () => { localStorage.setItem('craftbot.phone.asked', '1'); open() }

if (query.get('auto') && localStorage.getItem('craftbot.phone.asked')) open()
else if (apple && !home) show('apple')
else if (!supported) show('unsupported')
else if (Notification.permission === 'denied') show('blocked')
else if (Notification.permission === 'granted') subscribe().then(() => show('done'), () => show('ask'))
else show('ask')
"""


def welcome_page(sender_key: str) -> Tuple[str, Dict[str, str]]:
    steps = "".join(f"<li>{_t(f'phone_apple_step_{n}')}</li>" for n in (1, 2, 3))
    open_button = f'<button class="open">{_t("phone_open")}</button>'
    body = (
        f'<section id="ask" hidden><h1>{_t("phone_notify_title")}</h1><p>{_t("phone_notify_text")}</p>'
        f'<button class="main" id="on">{_t("phone_notify_on")}</button>'
        f'<button class="open">{_t("phone_notify_later")}</button><p role="alert" id="problem"></p></section>'
        f'<section id="apple" hidden><h1>{_t("phone_apple_title")}</h1><p>{_t("phone_apple_text")}</p>'
        f'<ol>{steps}</ol><button class="open">{_t("phone_apple_skip")}</button></section>'
        f'<section id="blocked" hidden><h1>{_t("phone_blocked_title")}</h1><p>{_t("phone_blocked_text")}</p>{open_button}</section>'
        f'<section id="unsupported" hidden><h1>{_t("phone_connected_title")}</h1><p>{_t("phone_unsupported_text")}</p>{open_button}</section>'
        f'<section id="done" hidden><h1>{_t("phone_done_title")}</h1><p>{_t("phone_notify_text")}</p>'
        f'<button class="open main">{_t("phone_open")}</button><button id="install" hidden>{_t("phone_install")}</button>'
        f'<button id="test">{_t("phone_test")}</button></section>'
    )
    data = {"key": sender_key, "failed": tui("phone_notify_failed")}
    return _page(
        tui("phone_connected_title"), body, _WELCOME_SCRIPT, data, manifest=True
    )


def removed_page() -> Tuple[str, Dict[str, str]]:
    """For a phone that is not connected any more, at an earlier address: a
    code works only at the newest one."""
    body = f"<h1>{_t('phone_removed_title')}</h1><p>{_t('phone_removed_text')}</p>"
    return _page(tui("phone_removed_title"), body, "", {}, manifest=False)


def _waiting_page() -> str:
    """What the phone itself shows while nothing answers. It tries again until
    something does. Everything is in it: there is nowhere to load from."""
    icon = base64.b64encode((ASSETS / "icon-180.png").read_bytes()).decode()
    return (
        f'<!DOCTYPE html><html lang="{html.escape(get_ui_language())}"><head>'
        '<meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f"<title>CraftBot</title><style>{_STYLE}</style></head><body><main>"
        f'<img src="data:image/png;base64,{icon}" alt="">'
        f"<h1>{_t('phone_waiting_title')}</h1><p>{_t('phone_waiting_text')}</p></main>"
        "<script>setTimeout(() => location.reload(), 4000)</script></body></html>"
    )


def service_worker() -> str:
    """sw.js with the page it shows on its own."""
    text = (ASSETS.parent / "sw.js").read_text(encoding="utf-8")
    return text.replace("__WAITING_PAGE__", json.dumps(_waiting_page()))
