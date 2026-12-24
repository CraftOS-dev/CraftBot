// Walk through what V1.5.0 added, on an isolated backend with the bundled
// Kanban app: node test/pty/parity.mjs <port> <stateDir>. Calls no model.
import { startTui, KEYS } from './driver.mjs'

const tui = await startTui({ port: Number(process.argv[2] ?? 7946), cols: 118, rows: 36, stateDir: process.argv[3] })
let failures = 0
const show = title => console.log(`\n===== ${title} =====\n${tui.screen().split('\n').map(l => l.trimEnd()).filter(Boolean).join('\n')}`)
const see = async (text, what) => {
  try {
    await tui.waitFor(text, { timeout: 9000, all: false })
  } catch {
    failures++
    console.log(`!! ${what}: ${text} not on screen`)
  }
}
const leader = async key => {
  tui.type(KEYS.ctrl('x'))
  await tui.settle(150)
  tui.type(key)
}
const home = async () => {
  for (let i = 0; i < 4 && !tui.screen().includes('Ask anything'); i++) {
    tui.type(KEYS.esc)
    await tui.settle(500)
  }
}
const steps = {
  async memory() {
    await leader(',')
    await see('General', 'settings')
    tui.type(KEYS.tab)
    await tui.settle(300)
    for (let i = 0; i < 12 && !/❯ Memory/.test(tui.screen()); i++) {
      tui.type(KEYS.down)
      await tui.settle(300)
    }
    await see('Last run', 'memory tab')
    show('Settings > Memory')
  },
  async app() {
    await leader('a')
    await see('Kanban', 'the app list')
    tui.type(KEYS.enter)
    await see('Sessions', 'the app tabs')
    for (let i = 0; i < 12 && !tui.screen().includes('[Sessions]'); i++) {
      tui.type(KEYS.tab)
      await tui.settle(250)
    }
    await see('New session', 'the sessions tab')
    show('App > Sessions')
    tui.type('n')
    await see('Start a new session in', 'a new session')
    show('App > new session')
    tui.type(KEYS.esc)
    await tui.settle(300)
    for (let i = 0; i < 12 && !tui.screen().includes('[Info]'); i++) {
      tui.type(KEYS.tab)
      await tui.settle(250)
    }
    await see('Safety check', 'the info tab')
    await tui.settle(4000)
    show('App > Info')
    for (let i = 0; i < 12 && !tui.screen().includes('[Settings]'); i++) {
      tui.type('[')
      await tui.settle(250)
    }
    for (let i = 0; i < 7; i++) {
      tui.type(KEYS.down)
      await tui.settle(120)
    }
    await see("Lock the app's code", 'the settings tab')
    show('App > Settings')
  },
  /** Needs an agent message in the main chat. */
  async comments() {
    tui.type(KEYS.ctrl('o'))
    await see('Transcript', 'the transcript')
    await tui.settle(500)
    tui.type('c')
    await tui.settle(300)
    tui.type('j')
    await tui.settle(200)
    show('Transcript > a passage')
    tui.type(KEYS.enter)
    await tui.settle(300)
    tui.type('Too early for us, start at 9.')
    await tui.settle(300)
    show('Transcript > the comment')
    tui.type(KEYS.enter)
    await see('goes with your next message', 'the comment')
    tui.type(KEYS.esc)
    await see('1 comment', 'the comment above the composer')
    show('Chat > the comment waits')
    tui.type(KEYS.backspace)
    await tui.settle(400)
    if (tui.screen().includes('1 comment')) {
      failures++
      console.log('!! Backspace did not take the comment back')
    }
  },
  async sessions() {
    await leader('s')
    await see('conversation', 'the sessions list')
    show('Sessions')
  },
}
try {
  await tui.waitFor('Ask anything', { timeout: 60000 })
  await tui.settle(800)
  for (const name of process.argv[4]?.split(',') ?? Object.keys(steps)) {
    await steps[name]()
    await home()
  }
  console.log(failures ? `\n${failures} problem(s)` : '\nall seen')
} catch (err) {
  failures++
  console.log(String(err))
} finally {
  await tui.stop()
  process.exit(failures ? 1 : 0)
}
