import { useDeferredValue, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Check, ExternalLink, Loader2, Pencil, Plus, Power, RotateCcw, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, IconButton } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal } from '../../hooks'
import { formatNumber, localeCompare } from '../../i18n/format'
import type { ManagedAccount } from './types'
import { AppTriggers, TriggersSection, accountLabel } from './ComposioTriggers'
import { hasAccounts, useComposioApps, type AppAccount, type AppConnection, type ComposioApp } from './useComposioApps'
import { useComposioTriggers } from './useComposioTriggers'
import {
  SettingsPanel,
  SettingsSearch,
  SettingsSection,
  SettingsRow,
  SettingsEmpty,
  SettingsSelect,
  SettingsInput,
  SettingsChevron,
} from './SettingsLayout'
import styles from './SettingsPage.module.css'
import tabStyles from './IntegrationsSettings.module.css'

/** Rows added each time the end of the list comes into view. */
const PAGE = 60

/** The app's logo; its initial until that has loaded, or when it has none. */
function AppLogo({ app, logoUrl }: { app: ComposioApp; logoUrl: string }) {
  const [state, setState] = useState<'loading' | 'loaded' | 'failed'>('loading')
  return (
    <span className={tabStyles.appLogo} aria-hidden>
      {state !== 'loaded' && app.name.charAt(0).toUpperCase()}
      {logoUrl && state !== 'failed' && (
        <img
          src={logoUrl.replace('{slug}', encodeURIComponent(app.slug))}
          alt=""
          loading="lazy"
          referrerPolicy="no-referrer"
          onLoad={() => setState('loaded')}
          onError={() => setState('failed')}
        />
      )}
    </span>
  )
}

const squash = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/** Name matches first, then category matches; the most used apps lead in each. */
function search(apps: ComposioApp[], query: string): ComposioApp[] {
  const text = query.trim().toLowerCase()
  if (!text) return apps
  const whole = squash(text)
  const exact: ComposioApp[] = []
  const named: ComposioApp[] = []
  const related: ComposioApp[] = []
  for (const app of apps) {
    const names = [squash(app.name), squash(app.slug)]
    if (whole && names.includes(whole)) exact.push(app)
    else if (whole && names.some(name => name.includes(whole))) named.push(app)
    else if (app.category.toLowerCase().includes(text)) related.push(app)
  }
  return [...exact, ...named, ...related]
}

/** Settings > Integrations > Composio: every app Composio offers, and the ones the user connected. */
export function ComposioApps({ accounts, onBack, onSignIn }: {
  accounts: ManagedAccount[]
  onBack: () => void
  /** Connect Composio itself again, when its sign-in ran out. */
  onSignIn: () => void
}) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const { modalProps, confirm } = useConfirmModal()
  const primary = accounts.find(a => a.isPrimary)?.identity ?? accounts[0]?.identity ?? ''
  const [picked, setPicked] = useState('')
  const account = accounts.some(a => a.identity === picked) ? picked : primary

  const names = useRef(new Map<string, string>())
  const nameOf = (slug: string) => names.current.get(slug) ?? slug
  const composio = useComposioApps(account, {
    connected: slug => showToast('success', t('settings:integrations.composio.connected', { name: nameOf(slug) })),
    ranOut: slug => showToast('error', t('settings:integrations.composio.signInRanOut', { name: nameOf(slug) })),
    timedOut: t('settings:integrations.composio.noAnswer'),
  })
  const { catalog, connections, waiting, check, problem } = composio
  const triggers = useComposioTriggers(account, composio.ask, composio.isConnected, {
    allowed: () => showToast('success', t('settings:integrations.composio.triggers.allowed')),
    ranOut: () => showToast('error', t('settings:integrations.composio.triggers.ranOut')),
  })

  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)
  /** Requests under way, by app or by account id. */
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set())
  const [open, setOpen] = useState('')
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null)

  const allApps = useMemo(() => {
    // An app newer than the catalog still shows once it is connected.
    const listed = new Set(catalog?.apps.map(app => app.slug))
    const extra = Object.keys(connections).filter(slug => !listed.has(slug) && hasAccounts(connections[slug]))
      .map((slug): ComposioApp => ({ slug, name: slug, category: '', signIn: 'browser', events: 0 }))
    return [...(catalog?.apps ?? []), ...extra]
  }, [catalog, connections])
  names.current = useMemo(() => new Map(allApps.map(app => [app.slug, app.name])), [allApps])

  const deferredQuery = useDeferredValue(query)
  const found = useMemo(() => search(allApps, deferredQuery), [allApps, deferredQuery])
  const mine = found.filter(app => hasAccounts(connections[app.slug])).sort((a, b) => localeCompare(a.name, b.name))
  const others = found.filter(app => !hasAccounts(connections[app.slug]))
  const visible = others.slice(0, limit)

  // Read the state of the apps on screen, once the list has settled.
  const visibleKey = visible.filter(app => app.signIn !== 'none').map(app => app.slug).join(' ')
  useEffect(() => {
    if (composio.loading || !visibleKey) return
    const timer = setTimeout(() => { void check(visibleKey.split(' ')) }, 400)
    return () => clearTimeout(timer)
  }, [check, composio.loading, visibleKey])

  const more = others.length > limit
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!more || !end.current) return
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setLimit(n => n + PAGE)
    }, { rootMargin: '300px' })
    observer.observe(end.current)
    return () => observer.disconnect()
  }, [more, limit])

  const run = async (key: string, work: () => Promise<void>) => {
    setBusy(previous => new Set(previous).add(key))
    await work()
    setBusy(previous => { const next = new Set(previous); next.delete(key); return next })
  }

  const connect = (app: ComposioApp, another = false) => {
    // Opened on the click itself: a tab opened after the answer is blocked.
    const tab = window.open('', '_blank')
    if (tab) {
      tab.opener = null
      tab.document.title = app.name
      tab.document.body.textContent = t('settings:integrations.composio.opening', { name: app.name })
    }
    void run(app.slug, async () => {
      const { link, error } = await composio.connect(app.slug, another)
      if (link && tab) tab.location.replace(link)
      else tab?.close()
      if (error) showToast('error', error)
    })
  }

  const disconnect = (app: ComposioApp, item: AppAccount) => confirm({
    title: t('settings:integrations.composio.disconnectTitle', { name: app.name }),
    message: t('settings:integrations.composio.disconnectMessage', { account: accountLabel(item), name: app.name }),
    confirmText: t('common:actions.disconnect'),
    variant: 'danger',
  }, () => {
    void run(item.id, async () => {
      const { done, error } = await composio.disconnect(app.slug, item.id)
      if (error) showToast('error', error)
      if (!done) return
      showToast('success', t('settings:integrations.composio.disconnected', { name: app.name }))
      // Its triggers went with it.
      if (triggers.triggers.length) void triggers.reload()
    })
  })

  const saveName = (app: ComposioApp, item: AppAccount) => {
    const text = editing?.text.trim()
    setEditing(null)
    if (!text || text === item.name) return
    void run(item.id, async () => {
      const { error } = await composio.rename(app.slug, item.id, text)
      if (error) showToast('error', error)
    })
  }

  const reload = () => {
    void composio.reload()
    void triggers.reload()
  }

  const spinner = <Loader2 size={14} className={styles.spinning} />
  const row = (app: ComposioApp, props: { warning?: string; tip?: string; onClick?: () => void }, control: ReactNode) => (
    <SettingsRow
      key={app.slug}
      label={app.name}
      icon={<AppLogo app={app} logoUrl={catalog?.logoUrl ?? ''} />}
      {...props}
    >
      {control}
    </SettingsRow>
  )

  const waitingControl = (app: ComposioApp) => (
    <>
      <Button
        variant="secondary"
        icon={<ExternalLink size={14} />}
        onClick={() => window.open(waiting[app.slug], '_blank', 'noopener')}
      >
        {t('settings:integrations.composio.openSignIn')}
      </Button>
      <span className={tabStyles.waiting} role="status" aria-label={t('settings:integrations.manage.waitingSignIn')}>
        {spinner}
        <span className={tabStyles.waitingText}>{t('settings:integrations.manage.waitingSignIn')}</span>
      </span>
      <IconButton
        icon={<X size={16} />}
        tooltip={t('common:actions.cancel')}
        aria-label={`${t('common:actions.cancel')}: ${app.name}`}
        onClick={() => composio.stopWaiting(app.slug)}
      />
    </>
  )

  const otherRow = (app: ComposioApp) => {
    if (waiting[app.slug]) return row(app, {}, waitingControl(app))
    if (app.signIn === 'none') {
      return row(app, {}, <span className={tabStyles.rowValue}>{t('settings:integrations.composio.noSignIn')}</span>)
    }
    const working = busy.has(app.slug)
    return row(app, {
      warning: connections[app.slug]?.error,
      tip: app.signIn === 'own_app' ? t('settings:integrations.composio.ownApp', { name: app.name }) : undefined,
    }, (
      <Button
        variant="secondary"
        icon={working ? spinner : <Plus size={14} />}
        disabled={working || !composio.isConnected}
        aria-label={`${t('common:actions.connect')}: ${app.name}`}
        onClick={() => connect(app)}
      >
        {t('common:actions.connect')}
      </Button>
    ))
  }

  const accountRow = (app: ComposioApp, item: AppAccount) => {
    const label = accountLabel(item)
    const working = busy.has(item.id)
    if (editing?.id === item.id) {
      return (
        <form key={item.id} onSubmit={event => { event.preventDefault(); saveName(app, item) }}>
          <SettingsRow label={item.user || item.id}>
            <SettingsInput
              autoFocus
              maxLength={60}
              aria-label={t('settings:integrations.manage.nickname')}
              placeholder={t('settings:integrations.manage.nicknamePlaceholder')}
              value={editing.text}
              onChange={event => setEditing({ id: item.id, text: event.target.value })}
              onKeyDown={event => { if (event.key === 'Escape') setEditing(null) }}
            />
            <IconButton
              type="submit"
              icon={<Check size={16} />}
              tooltip={t('common:actions.save')}
              aria-label={`${t('common:actions.save')}: ${label}`}
            />
          </SettingsRow>
        </form>
      )
    }
    return (
      <SettingsRow
        key={item.id}
        label={label}
        muted={!!item.status}
        warning={item.status ? t('settings:integrations.composio.expired') : undefined}
      >
        {working && spinner}
        <IconButton
          icon={<Pencil size={16} />}
          tooltip={t('common:actions.rename')}
          aria-label={`${t('common:actions.rename')}: ${label}`}
          disabled={working}
          onClick={() => setEditing({ id: item.id, text: item.name ?? '' })}
        />
        <IconButton
          icon={<Power size={16} />}
          tooltip={t('common:actions.disconnect')}
          aria-label={`${t('common:actions.disconnect')}: ${label}`}
          disabled={working}
          onClick={() => disconnect(app, item)}
        />
      </SettingsRow>
    )
  }

  const connectedRow = (app: ComposioApp, connection: AppConnection) => {
    const items = connection.accounts ?? []
    const expanded = open === app.slug
    const toggle = () => setOpen(expanded ? '' : app.slug)
    return (
      <div key={app.slug}>
        {row(app, {
          warning: connection.status === 'expired' ? t('settings:integrations.composio.expired') : undefined,
          onClick: toggle,
        }, (
          <>
            <span className={tabStyles.rowValue}>
              {items.length === 1 ? accountLabel(items[0]) : t('settings:integrations.accountCount', { count: items.length })}
            </span>
            <IconButton
              icon={<SettingsChevron open={expanded} />}
              aria-expanded={expanded}
              aria-label={`${t('settings:integrations.manageAccounts')}: ${app.name}`}
              onClick={event => { event.stopPropagation(); toggle() }}
            />
          </>
        ))}
        {expanded && (
          <div className={tabStyles.appAccounts}>
            {items.map(item => accountRow(app, item))}
            <SettingsRow label="">
              {waiting[app.slug] ? waitingControl(app) : (
                <Button
                  variant="secondary"
                  icon={busy.has(app.slug) ? spinner : <Plus size={14} />}
                  disabled={busy.has(app.slug) || !composio.isConnected}
                  onClick={() => connect(app, true)}
                >
                  {t('settings:integrations.manage.addAccount')}
                </Button>
              )}
            </SettingsRow>
            {app.events > 0 && connection.status === 'connected' && (
              <AppTriggers app={app} accounts={items} triggers={triggers} />
            )}
          </div>
        )}
      </div>
    )
  }

  const orphans = composio.loading ? [] : triggers.triggers.filter(trigger => !(
    connections[trigger.app]?.status === 'connected' && allApps.some(app => app.slug === trigger.app && app.events > 0)
  ))

  return (
    <SettingsPanel
      title="Composio"
      parent={{ label: t('settings:nav.integrations'), onClick: onBack }}
      actions={
        <Button
          variant="secondary"
          onClick={reload}
          disabled={composio.loading || !composio.isConnected}
          icon={<RotateCcw size={14} className={composio.loading ? styles.spinning : ''} />}
        >
          {t('common:actions.refresh')}
        </Button>
      }
    >
      <SettingsSearch
        value={query}
        onChange={text => { setQuery(text); setLimit(PAGE) }}
        placeholder={catalog
          ? t('settings:integrations.composio.searchCount', { total: formatNumber(catalog.apps.length) })
          : t('settings:integrations.composio.search')}
      />

      {problem && (
        <SettingsSection>
          <SettingsRow label={problem.text} warning={problem.text}>
            {problem.signedOut ? (
              <Button variant="secondary" onClick={onSignIn}>
                {t('settings:integrations.composio.signInAgain')}
              </Button>
            ) : (
              <Button variant="secondary" onClick={reload}>
                {t('common:actions.retry')}
              </Button>
            )}
          </SettingsRow>
        </SettingsSection>
      )}

      {accounts.length > 1 && (
        <SettingsSection>
          <SettingsRow label={t('settings:integrations.composio.account')}>
            <SettingsSelect
              aria-label={t('settings:integrations.composio.account')}
              value={account}
              onChange={event => { setPicked(event.target.value); setOpen('') }}
            >
              {accounts.map(item => (
                <option key={item.identity} value={item.identity}>{item.alias || item.identity}</option>
              ))}
            </SettingsSelect>
          </SettingsRow>
        </SettingsSection>
      )}

      {!catalog ? (
        !problem && (
          <SettingsSection>
            <SettingsEmpty>{t('settings:integrations.composio.loading')}</SettingsEmpty>
          </SettingsSection>
        )
      ) : (
        <>
          {!problem && (Object.values(connections).some(hasAccounts) || triggers.triggers.length > 0) && (
            <TriggersSection
              triggers={triggers}
              listening={accounts.find(a => a.identity === account)?.listen !== false}
              orphans={orphans}
              nameOf={nameOf}
            />
          )}
          {mine.length > 0 && (
            <SettingsSection title={t('settings:integrations.connected')}>
              {mine.map(app => connectedRow(app, connections[app.slug]))}
            </SettingsSection>
          )}
          {(others.length > 0 || mine.length === 0) && (
            <SettingsSection title={t('settings:integrations.composio.apps')}>
              {others.length === 0
                ? <SettingsEmpty>{t('settings:integrations.composio.noMatch')}</SettingsEmpty>
                : visible.map(otherRow)}
            </SettingsSection>
          )}
          {more && <div ref={end} />}
        </>
      )}

      <ConfirmModal {...modalProps} />
    </SettingsPanel>
  )
}
