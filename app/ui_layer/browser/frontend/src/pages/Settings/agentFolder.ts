/**
 * What the user drops into the import window: a folder, an archive or the file
 * an agent wrote. The browser hands over a folder's files, so the backend says
 * first which of them an import reads (app/agent_import/uploads.py), and only
 * those are sent.
 */
import type { FoundAgent } from './agentImport'

interface FolderFile { path: string; get: () => Promise<File> }
export type Dropped = { file: File } | { folder: string; files: FolderFile[] }

// Never read, and often very large.
const SKIPPED = new Set(['node_modules', '.git', '.venv', 'venv', '__pycache__'])
const MAX_FILES = 50_000

async function entriesOf(folder: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
  const reader = folder.createReader(), all: FileSystemEntry[] = []
  for (;;) {
    const some = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject))
    if (!some.length) return all
    all.push(...some)
  }
}

async function filesIn(folder: FileSystemDirectoryEntry, prefix = '', found: FolderFile[] = []): Promise<FolderFile[]> {
  for (const entry of await entriesOf(folder)) {
    if (found.length > MAX_FILES) break
    if (entry.isFile) {
      found.push({ path: prefix + entry.name, get: () => new Promise((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject)) })
    } else if (!SKIPPED.has(entry.name)) {
      await filesIn(entry as FileSystemDirectoryEntry, `${prefix}${entry.name}/`, found)
    }
  }
  return found
}

/** Must be called in the drop event itself: afterwards the browser forgets
 *  what was dropped. */
export function readDrop(data: DataTransfer): Promise<Dropped | null> {
  const entry = data.items[0]?.webkitGetAsEntry?.()
  const [file] = data.files
  if (entry?.isDirectory) return filesIn(entry as FileSystemDirectoryEntry).then(files => ({ folder: entry.name, files }))
  return Promise.resolve(file ? { file } : null)
}

/** The browser's own window to choose a file or a folder. */
export function choose(folder: boolean): Promise<Dropped | null> {
  return new Promise(resolve => {
    const input = document.createElement('input')
    input.type = 'file'
    input.webkitdirectory = folder
    if (!folder) input.accept = '.json,.zip,.md,.txt'
    input.addEventListener('cancel', () => resolve(null))
    input.addEventListener('change', () => {
      const files = Array.from(input.files ?? [])
      if (!files.length) return resolve(null)
      if (!folder) return resolve({ file: files[0] })
      const [name] = files[0].webkitRelativePath.split('/')
      resolve({ folder: name, files: files.map(file => ({ path: file.webkitRelativePath.slice(name.length + 1), get: async () => file })) })
    })
    input.click()
  })
}

type Answer = { success: boolean; error?: string; wanted?: string[]; agents?: FoundAgent[] }

async function post(path: string, body: BodyInit, json = false): Promise<Answer> {
  const reply = await fetch(`/api/agent-import/${path}`, { method: 'POST', body, headers: json ? { 'Content-Type': 'application/json' } : undefined })
  return await reply.json() as Answer
}

/** Hand it to CraftBot. Returns the agents in it, or an error for the user. */
export async function upload(source: string, dropped: Dropped): Promise<Answer> {
  const form = new FormData()
  form.append('source', source)
  if ('file' in dropped) {
    form.append('name', dropped.file.name.replace(/\.[^.]+$/, ''))
    form.append(`file:${dropped.file.name}`, dropped.file)
    return post('file', form)
  }
  const listed = await post('list', JSON.stringify({ paths: dropped.files.map(file => file.path) }), true)
  if (!listed.success || !listed.wanted) return listed
  const wanted = new Set(listed.wanted)
  form.append('name', dropped.folder)
  for (const file of dropped.files) if (wanted.has(file.path)) form.append(`file:${file.path}`, await file.get())
  return post('folder', form)
}
