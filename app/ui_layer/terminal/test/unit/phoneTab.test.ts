/** Settings > Phone in the terminal: what it shows, and the code to connect with. */
import { receive } from './inbound'
import { PassThrough } from 'node:stream'
import { createElement } from 'react'
import { render } from 'ink'
import { Provider } from 'react-redux'
import { afterEach, describe, expect, it } from 'vitest'
import { TabContext } from '../../src/screens/settings/tabContext'
import { PhoneTab } from '../../src/screens/settings/tabs/PhoneTab'
import { store } from '../../src/state/store'
import { setPhoneAccess, type PhoneAccessState } from '../../../browser/frontend/src/store/slices/phoneSlice'

const ON: PhoneAccessState = {
  enabled: true,
  status: 'on',
  error: '',
  url: 'https://one.example',
  ownAddress: '',
  port: 7931,
  devices: [{ id: 'p1', name: 'iPhone', createdAt: 1_700_000_000, seenAt: 1_700_000_000, notifications: true }],
}

const settle = () => new Promise(done => setTimeout(done, 60))
let app: ReturnType<typeof render> | null = null

function show() {
  let frame = ''
  const stdout = Object.assign(new PassThrough(), { columns: 100, rows: 50 }) as unknown as NodeJS.WriteStream
  stdout.write = ((text: string) => { if (text.trim()) frame = text; return true }) as typeof stdout.write
  const tab = { active: true, width: 76, height: 44, setHandler: () => {}, setHints: () => {} }
  const page = createElement(Provider, { store, children: createElement(TabContext.Provider, { value: tab }, createElement(PhoneTab)) })
  app = render(page, { stdout, debug: true, exitOnCtrlC: false, patchConsole: false })
  return { text: () => frame }
}

afterEach(() => app?.unmount())

describe('PhoneTab', () => {
  it('lists the phones while phone access is on', async () => {
    store.dispatch(setPhoneAccess(ON))
    const screen = show()
    await settle()
    expect(screen.text()).toContain('iPhone')
    expect(screen.text()).toContain('Connect a phone')
  })

  it('shows only the switch while it is off', async () => {
    store.dispatch(setPhoneAccess({ ...ON, enabled: false, status: 'off', url: '' }))
    const screen = show()
    await settle()
    expect(screen.text()).toContain('Phone access')
    expect(screen.text()).not.toContain('Connect a phone')
  })

  it('shows the code until a phone has used it', async () => {
    store.dispatch(setPhoneAccess(ON))
    const screen = show()
    await settle()
    const row = '10'.repeat(12) + '1'
    await receive({ type: 'phone_pair', data: { success: true, code: 'ABCD-EFGH', url: 'https://one.example/phone/pair', expiresAt: Date.now() / 1000 + 600, qr: Array(25).fill(row) } })
    await settle()
    expect(screen.text()).toContain('ABCD-EFGH')
    expect(screen.text()).toMatch(/[█▀▄]{4}|(?:[█▀▄] ){4}/)
    store.dispatch(setPhoneAccess({ ...ON, devices: [...ON.devices, { ...ON.devices[0], id: 'p2', name: 'Android' }] }))
    await settle()
    expect(screen.text()).not.toContain('ABCD-EFGH')
    expect(screen.text()).toContain('Android')
  })
})
