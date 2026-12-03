import { useEffect, useMemo, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { useToast } from '../../contexts/ToastContext'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import { frameworkInstallFinished, frameworkInstallStarted } from '../../store/slices/agentAppSlice'
import { frameworkRequest, type FrameworkHostSnapshot, type FrameworkInstallJob } from './frameworkApi'
import { frameworkRoute } from './frameworkIdentity'

/** A readable name for a source with no catalogue entry: its last path segment. */
const sourceName = (source: { id: string } | { from: string }) =>
  'id' in source ? source.id : source.from.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || source.from

/** Bind CraftBot's existing creation dialog to the upstream host, without legacy scaffolding. */
export function useFrameworkCreation(onClose: () => void) {
  const navigate = useNavigate()
  const dispatch = useAppDispatch()
  const { requestAgentAppList } = useWebSocket()
  const { showToast } = useToast()
  const connected = useAppSelector(s => s.connection.connected)
  // Running installs live in the store so the sidebar can show them.
  const installs = useAppSelector(s => s.agentApp.frameworkInstalls)
  const pendingKey = Object.values(installs).filter(install => install.status === 'running').map(install => install.jobId).join('\n')
  const pending = useMemo(() => pendingKey ? pendingKey.split('\n') : [], [pendingKey])
  const reported = useRef(new Set<string>())
  useEffect(() => {
    if (!connected || !pending.length) return
    let active = true, timer: number
    const refresh = async () => {
      try {
        const snapshot = await frameworkRequest<FrameworkHostSnapshot>({ operation: 'snapshot' })
        if (!active) return
        for (const job of snapshot.jobs.filter(job => pending.includes(job.id))) {
          const done = job.status !== 'running'
          if (done && reported.current.has(job.id)) continue
          const problem = job.error || job.linkError || job.steps.find(step => step.error)?.error
          const installed = job.status === 'success' && !problem
          const appRoute = job.result?.dir && job.result?.id ? frameworkRoute(job.result.dir, job.result.id) : null
          showToast(job.status === 'running' ? 'info' : job.status === 'success' && !problem ? 'success' : 'error',
            job.status === 'running' ? 'Installing app…' : installed ? 'App installed' : 'App installation needs attention', undefined, {
              key: `framework-install:${job.id}`, sticky: !done,
              detail: problem,
              actions: installed && appRoute ? [{ label: 'Open app', onClick: () => navigate(appRoute) }] : undefined,
            })
          if (done) {
            reported.current.add(job.id)
            dispatch(frameworkInstallFinished({ jobId: job.id, path: job.result?.dir, appId: job.result?.id }))
            requestAgentAppList()
          }
        }
      } catch (error) {
        if (active) showToast('error', 'Could not check installation progress', undefined, { key: 'framework-install-refresh', detail: String(error) })
      }
      if (active) timer = window.setTimeout(refresh, 2500)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [connected, pending, dispatch, navigate, requestAgentAppList, showToast])

  const start = async (activity: string, request: string, creation?: { name: unknown; authMode: unknown; uiTheme: unknown }) => {
    if (!connected) throw new Error('Reconnect to CraftBot before continuing.')
    const result = await frameworkRequest<{ sessionId: string }>({ operation: 'workflow', activity, request, ...(creation ? { creation } : {}) })
    return result.sessionId
  }
  const workflow = async (activity: string, request: string) => {
    const sessionId = await start(activity, request)
    onClose(); navigate(`/session/${sessionId}`)
  }
  /** `name` labels the sidebar row while it installs (the catalogue name, when known). */
  const install = async (source: { id: string } | { from: string }, name?: string) => {
    if (!connected) throw new Error('Reconnect to CraftBot before continuing.')
    const inspection = await frameworkRequest<{ status: string; data?: { installable: boolean; kind?: string; reason?: string }; stderr?: string }>({ operation: 'inspect', ...source })
    if (inspection.status !== 'success' || !inspection.data) throw new Error(inspection.stderr || 'Could not inspect this source.')
    if (!inspection.data.installable) {
      // An Agent App with an unavailable toolkit is not a foreign app to
      // rebuild automatically. Show the upstream refusal before starting work.
      if (inspection.data.kind === 'agent-app') throw new Error(inspection.data.reason || 'This app cannot be installed with the available toolkits.')
      await workflow('convert', `Import or convert this source using the importer workflow: ${'id' in source ? source.id : source.from}`)
      return
    }
    const job = await frameworkRequest<FrameworkInstallJob>({ operation: 'install', package: source })
    dispatch(frameworkInstallStarted({ jobId: job.id, name: name || sourceName(source) }))
    showToast('info', 'Installing app…', undefined, { key: `framework-install:${job.id}`, sticky: true })
    onClose()
  }
  /** Start a build from the Build tab, which then shows its questions and requirements review: its session. */
  const create = async (config: Record<string, unknown>, files: File[], icon: File | null): Promise<string> => {
    if (!connected) throw new Error('Reconnect to CraftBot before continuing.')
    const references: { name: string; path: string; kind: string }[] = []
    for (const file of [...files, ...(icon ? [icon] : [])]) {
      const body = new FormData(); body.append('file', file)
      const response = await fetch('/api/agent-app/stage', { method: 'POST', body })
      const result = await response.json() as { path?: string; error?: string }
      if (!response.ok || !result.path) throw new Error(result.error || `Could not upload ${file.name}`)
      references.push({ name: file.name, path: result.path, kind: file === icon ? 'icon' : 'reference' })
    }
    return start('create', `Create an app using these preferences. Use the framework's supported blueprint and styling options to match the requested design. Copy staged references into the app's reference directory.\n${JSON.stringify({ ...config, attachments: references }, null, 2)}`, { name: config.name, authMode: config.authMode, uiTheme: config.uiTheme })
  }
  return { install, create }
}
