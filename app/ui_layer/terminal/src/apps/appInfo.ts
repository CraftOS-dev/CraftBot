/**
 * What there is to know about an Agent App, as lines: the facts of the
 * browser's Info tab (AppInfoTab) and the app's safety check. A fact nobody
 * knows has no line. Pure, so it can be tested on its own.
 */
import { formatDate, formatDateTime } from '../../../browser/frontend/src/i18n/format'
import type { useAppInfo } from '../../../browser/frontend/src/features/agentApps/panel/useAppInfo'
import type { RegistryApp } from './framework'

export type AppInfo = ReturnType<typeof useAppInfo>['info']
/** Translate with a full key ("agentapp:info.about"). */
export type Translate = (key: string, options?: Record<string, unknown>) => string

export type InfoLine =
  | { kind: 'heading'; text: string }
  | { kind: 'text'; text: string }
  | { kind: 'fact'; label: string; value: string; note?: string }
  | { kind: 'step'; state: 'passed' | 'failed' | 'unchecked'; text: string; detail?: string }

const TRANSPORTS: Record<string, string> = { http: 'HTTP', mcp: 'MCP' }
const SOURCES: Record<string, string> = { marketplace: 'marketplace', folder: 'folder', zip: 'zip', git: 'git' }

// The framework names each step in its own output; what follows the name in
// brackets explains it to a builder.
const STEPS: Record<string, string> = {
  'framework files': 'files',
  ownership: 'system',
  'version control': 'repository',
  build: 'build',
  'operations resolve': 'commands',
  'operations resolve + events declared': 'commands',
  'describe budget': 'screens',
  transports: 'transports',
  'multi-user access': 'signIn',
}

export function stepLabel(t: Translate, name: string): string {
  const id = STEPS[name.split(' (')[0]]
  if (id) return t(`agentapp:check.steps.${id}`)
  return /self-tests?$/.test(name) ? t('agentapp:check.steps.selfTests') : name
}

const day = (at: string) => formatDate(new Date(at), { year: 'numeric', month: 'short', day: 'numeric' })

export function infoLines(t: Translate, app: RegistryApp, info: AppInfo, options: {
  /** The safety check is running. */
  checking: boolean
  bytes: (size: number) => string
  /** Key names shown beside what they do. */
  keys: { check: string; update: string }
}): InfoLine[] {
  const remote = !!app.connection
  const lines: InfoLine[] = []
  const section = (heading: string, facts: (InfoLine | null)[]) => {
    const known = facts.filter(line => line !== null)
    if (known.length) lines.push({ kind: 'heading', text: t(heading) }, ...known)
  }
  const fact = (label: string, value: string | null | undefined, note?: string): InfoLine | null =>
    value ? { kind: 'fact', label: t(label), value, note } : null

  section('agentapp:info.about', [info.about ? { kind: 'text', text: info.about } : null])
  section('agentapp:info.versions', [
    fact('agentapp:info.app', info.version),
    fact('agentapp:info.framework', info.framework),
    fact('agentapp:info.adapter', info.adapter, info.adapterUpdate ? `${options.keys.update} ${t('agentapp:info.updateTo', { version: info.adapterUpdate })}` : undefined),
    fact('agentapp:info.protocol', info.protocol),
    fact('agentapp:info.builtFor', info.builtFor),
  ])
  section('agentapp:info.running', [
    fact('agentapp:info.address', (info.address ?? app.url)?.replace(/^http:\/\//, '')),
    remote ? null : fact('agentapp:info.since', app.status === 'stopped' ? t('agentapp:info.notRunning') : info.startedAt && formatDateTime(new Date(info.startedAt))),
    fact('agentapp:info.data', info.dataBytes == null ? null : options.bytes(info.dataBytes)),
  ])
  if (!remote) {
    const check = info.check
    const result = options.checking ? t('agentapp:check.checking')
      : !check ? t('agentapp:check.never')
      : t(check.ok ? 'agentapp:check.passed' : 'agentapp:check.failed', { date: day(check.at) })
    lines.push({ kind: 'heading', text: t('agentapp:check.title') })
    lines.push({ kind: 'fact', label: result, value: '', note: options.checking ? undefined : `${options.keys.check} ${t(check ? 'agentapp:check.again' : 'agentapp:check.run')}` })
    if (!options.checking) {
      for (const step of check?.steps ?? []) {
        const text = stepLabel(t, step.name)
        lines.push({
          kind: 'step',
          state: step.state,
          text: step.state === 'unchecked' ? t('agentapp:check.unchecked', { step: text }) : text,
          detail: step.state === 'failed' && step.detail ? step.detail : undefined,
        })
      }
    }
  }
  section('agentapp:info.access', [
    remote ? null : fact('agentapp:info.signIn', t(info.signIn === 'multi-user' ? 'agentapp:info.signInEach' : 'agentapp:info.signInOpen')),
    fact('agentapp:info.account', info.account),
    fact('agentapp:info.accessUntil', info.accessUntil && formatDateTime(new Date(info.accessUntil))),
    fact('agentapp:info.transports', info.transports?.map(kind => TRANSPORTS[kind] ?? t('agentapp:info.commandLine')).join(', ')),
    info.integrations ? fact('agentapp:info.accounts', info.integrations.map(item => item.name).join(', ') || t('common:status.none')) : null,
  ])
  section('agentapp:info.builtWith', [
    fact('agentapp:info.interface', info.interface),
    fact('agentapp:info.database', info.pocketbase && `PocketBase ${info.pocketbase}`),
    fact('agentapp:info.blueprint', info.blueprint),
  ])
  const folder = info.path ?? (remote ? undefined : app.path)
  if (folder) {
    const kind = info.source?.kind
    section('agentapp:info.source', [
      info.source ? fact('agentapp:info.installedFrom', kind === 'github' ? 'GitHub' : t(`agentapp:info.from.${SOURCES[kind ?? ''] ?? 'made'}`)) : null,
      fact('agentapp:info.repository', info.source?.url?.replace('https://github.com/', '')),
      fact('agentapp:info.installed', info.installedAt && day(info.installedAt)),
      fact('agentapp:info.folder', folder),
      fact('agentapp:info.manual', info.manual),
      fact('settings:agentApp.projectId', app.id),
    ])
  }
  return lines
}
