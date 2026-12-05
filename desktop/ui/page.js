// The app's own page: shown until CraftBot is installed and running, and
// again whenever it stops. The app (src/agent.rs) decides when to switch
// the window to CraftBot's UI; this page only renders state and forwards
// the buttons.
'use strict'

const { invoke } = window.__TAURI__.core
const $ = (id) => document.getElementById(id)

const LABELS = {
  notInstalled: 'Install CraftBot',
  stopped: 'Start CraftBot',
  running: 'Open CraftBot',
}

function render(v) {
  const busy = v.busy !== null
  const starting = v.phase === 'starting'

  const status = $('status')
  status.textContent = v.error || v.status
  status.classList.toggle('error', !!v.error)

  const bar = $('bar')
  bar.hidden = !(busy || starting)
  bar.classList.toggle('indeterminate', v.progress === null)
  $('fill').style.width = v.progress === null ? '' : `${Math.round(v.progress * 100)}%`

  const primary = $('primary')
  let label = LABELS[v.phase]
  if (v.phase === 'notInstalled' && v.setupFailed) label = 'Repair'
  else if (v.error && v.phase === 'stopped') label = 'Try Again'
  primary.hidden = busy || starting || !label
  primary.textContent = label || ''

  $('where').hidden = v.phase !== 'notInstalled' || busy
  $('dir').textContent = elide(v.installDir, 64)
  $('change').hidden = !v.canChangeDir

  const details = $('details')
  details.hidden = !(v.error && v.details)
  if (details.textContent !== v.details) details.textContent = v.details

  const known = !['', 'latest', 'dev', 'unknown'].includes(v.version)
  $('version').textContent = known ? `Version ${v.version}` : ''
}

// Shorten from the middle so both the start and the final folder stay
// readable, as the setup window does.
function elide(text, limit) {
  if (text.length <= limit) return text
  const keep = Math.floor((limit - 1) / 2)
  return `${text.slice(0, keep)}…${text.slice(-keep)}`
}

async function poll() {
  try {
    render(await invoke('state'))
  } catch (e) {
    console.error(e)
  }
}

$('primary').addEventListener('click', () => invoke('primary').then(poll))
$('change').addEventListener('click', () => invoke('choose_location'))
$('log').addEventListener('click', () => invoke('open_log'))

poll()
setInterval(poll, 400)
