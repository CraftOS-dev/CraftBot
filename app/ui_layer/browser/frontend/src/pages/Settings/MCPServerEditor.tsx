import { useEffect, useRef, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton, InfoTip, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import {
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsField,
  SettingsToggle,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import tabStyles from './MCPSettings.module.css'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import type { MCPServerConfig } from '../../store/slices/mcpSettingsSlice'
import { buildServerForm, initialEnvKeys, initialHeaderRows, initialUrl, type Transport } from './mcpServerForm'

/**
 * Add or edit one MCP server with a form instead of raw JSON.
 *
 * Secrets are write-only: the backend never sends env or header values, so
 * rows that already have a value start empty and say so. A row left empty
 * is sent as `value: null`, which keeps the stored value; typing replaces
 * it; removing the row deletes it (see mcpServerForm). Validation is the
 * backend's (the same rules as mcp_config.json); its message is shown as a
 * toast as-is.
 */

const TRANSPORTS: Transport[] = ['http', 'stdio', 'sse', 'websocket']

interface Row {
  id: number
  name: string
  value: string
  /** A value is stored on the backend; empty input keeps it. */
  stored: boolean
  uses?: string[]
}

interface Props {
  mode: 'create' | 'edit'
  server?: MCPServerConfig | null
  onClose: () => void
}

let nextRowId = 1
const row = (name = '', stored = false, uses?: string[]): Row => ({
  id: nextRowId++,
  name,
  value: '',
  stored,
  uses,
})

export function MCPServerEditor({ mode, server, onClose }: Props) {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()

  const [name, setName] = useState(server?.name ?? '')
  const [description, setDescription] = useState(server?.description ?? '')
  const [transport, setTransport] = useState<Transport>(
    (TRANSPORTS as string[]).includes(server?.transport ?? '')
      ? (server!.transport as Transport)
      : mode === 'create' ? 'http' : 'stdio',
  )
  const [url, setUrl] = useState(() => initialUrl(server))
  const [command, setCommand] = useState(server?.command ?? '')
  // Write-only like env: saved arguments are kept unless replaced.
  const [args, setArgs] = useState('')
  const savedArgs = server?.args_count ?? 0
  const [clearArgs, setClearArgs] = useState(false)
  const [timeout, setTimeoutValue] = useState(server?.timeout != null ? String(server.timeout) : '')
  const [headers, setHeaders] = useState<Row[]>(
    () => initialHeaderRows(server).map(([name, stored, uses]) => row(name, stored, uses)),
  )
  const [env, setEnv] = useState<Row[]>(
    () => initialEnvKeys(server).map(([key, isSet]) => row(key, isSet)),
  )
  const [saving, setSaving] = useState(false)
  const savingName = useRef('')

  useEffect(() => onMessage('mcp_save_server', (data: unknown) => {
    const d = data as { success: boolean; message?: string; name?: string }
    if (d.name !== savingName.current) return
    setSaving(false)
    if (d.success) {
      showToast('success', d.message || t('settings:mcp.toast.configSaved'))
      onClose()
    } else {
      showToast('error', d.message || t('settings:mcp.toast.configFailed'))
    }
  }), [onMessage, showToast, onClose, t])

  const isUrlTransport = transport !== 'stdio'
  const keptHeaders = transport !== 'http' ? headers.filter(r => r.stored).length : 0
  const urlKept = mode === 'edit' && isUrlTransport && !url && !!server?.url

  const update = (setter: typeof setHeaders, id: number, patch: Partial<Row>) =>
    setter(rows => rows.map(r => (r.id === id ? { ...r, ...patch } : r)))

  const submit = () => {
    const result = buildServerForm({
      mode, name, description, transport, url, urlKept, command, args, savedArgs, clearArgs, timeout, headers, env,
    })
    if ('error' in result) {
      showToast(
        'error',
        result.error === 'duplicate'
          ? t('settings:mcp.editor.duplicate', { name: result.name })
          : t(`settings:mcp.editor.${result.error}`),
      )
      return
    }
    savingName.current = name.trim()
    setSaving(true)
    send('mcp_save_server', { server: result.form, create: mode === 'create' })
  }

  const renderRows = (
    rows: Row[],
    setter: typeof setHeaders,
    nameLabel: string,
    valueLabel: string,
    addLabel: string,
  ) => (
    <SettingsBlock>
      {rows.map(r => (
        <div key={r.id} className={tabStyles.kvRow}>
          <div className={tabStyles.kvName}>
            <SettingsInput
              wide
              type="text"
              aria-label={nameLabel}
              placeholder={nameLabel}
              value={r.name}
              disabled={r.stored}
              onChange={e => update(setter, r.id, { name: e.target.value })}
            />
            {r.uses && r.uses.length > 0 && (
              <InfoTip
                label={r.name}
                lines={[t('settings:mcp.editor.uses', { keys: r.uses.join(', ') })]}
              />
            )}
          </div>
          <SettingsInput
            wide
            type="password"
            autoComplete="off"
            aria-label={valueLabel}
            placeholder={r.stored ? t('settings:mcp.editor.keepValue') : valueLabel}
            value={r.value}
            onChange={e => update(setter, r.id, { value: e.target.value })}
          />
          <IconButton
            icon={<Trash2 size={16} />}
            tooltip={t('settings:mcp.remove')}
            onClick={() => setter(list => list.filter(x => x.id !== r.id))}
          />
        </div>
      ))}
      <Button
        variant="secondary"
        className={tabStyles.addRow}
        icon={<Plus size={14} />}
        onClick={() => setter(list => [...list, row()])}
      >
        {addLabel}
      </Button>
    </SettingsBlock>
  )

  return (
    <Modal
      isOpen
      onClose={onClose}
      size="md"
      title={mode === 'create'
        ? t('settings:mcp.editor.createTitle')
        : t('settings:mcp.editor.editTitle', { name: server?.name })}
    >
      <ModalBody className={layout.inModal}>
        <SettingsSection>
          <SettingsRow label={t('settings:mcp.editor.name')}>
            <SettingsInput
              type="text"
              aria-label={t('settings:mcp.editor.name')}
              value={name}
              disabled={mode === 'edit'}
              onChange={e => setName(e.target.value)}
            />
          </SettingsRow>
          <SettingsField label={t('settings:mcp.editor.description')}>
            <textarea
              className={`${layout.textarea} ${layout.textareaProse}`}
              aria-label={t('settings:mcp.editor.description')}
              rows={3}
              value={description}
              onChange={e => setDescription(e.target.value)}
            />
          </SettingsField>
        </SettingsSection>

        <SettingsSection title={t('settings:mcp.editor.connection')}>
          <SettingsRow
            label={t('settings:mcp.editor.transport')}
            warning={keptHeaders > 0 ? t('settings:mcp.editor.headersKept', { count: keptHeaders }) : undefined}
          >
            <SettingsSelect
              aria-label={t('settings:mcp.editor.transport')}
              value={transport}
              onChange={e => setTransport(e.target.value as Transport)}
            >
              {TRANSPORTS.map(value => (
                <option key={value} value={value}>
                  {t(`settings:mcp.editor.transports.${value}`)}
                </option>
              ))}
            </SettingsSelect>
          </SettingsRow>
          {isUrlTransport ? (
            <SettingsRow
              label={t('settings:mcp.editor.url')}
              tip={urlKept ? t('settings:mcp.editor.urlKept') : undefined}
            >
              <SettingsInput
                type="text"
                aria-label={t('settings:mcp.editor.url')}
                value={url}
                placeholder={urlKept ? server?.url ?? '' : 'https://example.com/mcp'}
                onChange={e => setUrl(e.target.value)}
              />
            </SettingsRow>
          ) : (
            <SettingsRow label={t('settings:mcp.editor.command')}>
              <SettingsInput
                type="text"
                aria-label={t('settings:mcp.editor.command')}
                value={command}
                placeholder="npx"
                onChange={e => setCommand(e.target.value)}
              />
            </SettingsRow>
          )}
          {transport === 'http' && (
            <SettingsRow label={t('settings:mcp.editor.timeout')}>
              <SettingsInput
                type="number"
                aria-label={t('settings:mcp.editor.timeout')}
                min={1}
                max={300}
                value={timeout}
                placeholder="30"
                onChange={e => setTimeoutValue(e.target.value)}
              />
            </SettingsRow>
          )}
          {!isUrlTransport && (
            <SettingsField label={t('settings:mcp.editor.args')}>
              <textarea
                className={`${layout.textarea} ${layout.textareaCompact}`}
                aria-label={t('settings:mcp.editor.args')}
                rows={3}
                value={args}
                placeholder={savedArgs > 0 && !clearArgs ? t('settings:mcp.editor.argsKept', { count: savedArgs }) : ''}
                onChange={e => setArgs(e.target.value)}
                spellCheck={false}
              />
            </SettingsField>
          )}
          {!isUrlTransport && savedArgs > 0 && !args.trim() && (
            <SettingsRow label={t('settings:mcp.editor.clearArgs', { count: savedArgs })}>
              <SettingsToggle
                checked={clearArgs}
                onChange={setClearArgs}
                label={t('settings:mcp.editor.clearArgs', { count: savedArgs })}
              />
            </SettingsRow>
          )}
        </SettingsSection>

        {transport === 'http' && (
          <SettingsSection title={t('settings:mcp.editor.headers')} tip={t('settings:mcp.editor.headersHint')}>
            {renderRows(
              headers,
              setHeaders,
              t('settings:mcp.editor.headerName'),
              t('settings:mcp.editor.headerValue'),
              t('settings:mcp.editor.addHeader'),
            )}
          </SettingsSection>
        )}

        <SettingsSection title={t('settings:mcp.editor.env')} tip={t('settings:mcp.editor.envHint')}>
          {renderRows(
            env,
            setEnv,
            t('settings:mcp.editor.envKey'),
            t('settings:mcp.editor.envValue'),
            t('settings:mcp.editor.addEnv'),
          )}
        </SettingsSection>
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose}>
          {t('common:actions.cancel')}
        </Button>
        <Button variant="primary" onClick={submit} disabled={saving}>
          {saving ? t('common:status.saving') : t('common:actions.save')}
        </Button>
      </ModalFooter>
    </Modal>
  )
}
