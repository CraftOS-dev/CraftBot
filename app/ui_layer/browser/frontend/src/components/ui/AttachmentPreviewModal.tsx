import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ExternalLink, FolderOpen } from 'lucide-react'
import { usePersistedState } from '../../hooks/usePersistedState'
import { UI_STATE } from '../../store/uiState'
import { Modal } from './Modal'
import { MarkdownContent } from './MarkdownContent'
import styles from './AttachmentPreviewModal.module.css'

// A single shape that covers both pre-send attachments (base64 in memory)
// and sent attachments stored on the server (fetched by URL).
export interface AttachmentPreviewItem {
  name: string
  type: string
  size: number
  content?: string  // base64 — preferred when available
  url?: string      // backend URL — used when content is not provided
  path?: string     // where the file is stored, for the open actions
  /** A video carried over from the chat: where to start, and whether it was
   *  playing. */
  startAt?: number
  autoPlay?: boolean
}

export interface AttachmentPreviewModalProps {
  isOpen: boolean
  attachment: AttachmentPreviewItem | null
  onClose: () => void
  /** Shown for pictures and videos, which have no such buttons in the chat. */
  onOpenFile?: (path: string) => void
  onOpenFolder?: (path: string) => void
}

const TEXT_MIMES = new Set([
  'application/json', 'application/xml', 'application/javascript',
  'application/typescript', 'application/yaml', 'application/toml',
  'application/csv', 'application/x-sh',
])
const TEXT_EXT_RE = /\.(txt|md|csv|json|xml|yaml|yml|toml|sh|py|js|ts|jsx|tsx|css|html|htm|env|log|ini|cfg|conf)$/i

function classify(att: AttachmentPreviewItem) {
  const isImage = att.type.startsWith('image/')
  const isVideo = att.type.startsWith('video/')
  const isPdf = att.type === 'application/pdf' || att.name.toLowerCase().endsWith('.pdf')
  const isText = !isImage && !isVideo && !isPdf && (
    att.type.startsWith('text/')
    || TEXT_MIMES.has(att.type)
    || TEXT_EXT_RE.test(att.name)
  )
  const isMarkdown = isText && att.name.toLowerCase().endsWith('.md')
  return { isImage, isVideo, isPdf, isText, isMarkdown }
}

function formatFileSize(bytes: number): string {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i]
}

export function AttachmentPreviewModal({
  isOpen, attachment, onClose, onOpenFile, onOpenFolder,
}: AttachmentPreviewModalProps) {
  const { t } = useTranslation(['components', 'common'])
  // Memoized: classify() returns a new object each call, and an unstable
  // identity here would re-trigger the fetch effect below on every render
  // it itself causes (infinite fetch/abort loop).
  const kind = useMemo(() => (attachment ? classify(attachment) : null), [attachment])

  const imageSrc = useMemo(() => {
    if (!attachment || !kind?.isImage) return null
    if (attachment.content) return `data:${attachment.type};base64,${attachment.content}`
    return attachment.url ?? null
  }, [attachment, kind])

  const videoSrc = useMemo(() => {
    if (!attachment || !kind?.isVideo) return null
    if (attachment.content) return `data:${attachment.type};base64,${attachment.content}`
    return attachment.url ?? null
  }, [attachment, kind])

  // PDFs from base64 need a Blob URL so the iframe can load them; PDFs from
  // a backend URL can be loaded directly by the browser's PDF viewer.
  const pdfBlobUrl = useMemo(() => {
    if (!attachment || !kind?.isPdf || !attachment.content) return null
    try {
      const bytes = Uint8Array.from(atob(attachment.content), c => c.charCodeAt(0))
      return URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
    } catch {
      return null
    }
  }, [attachment, kind])

  useEffect(() => {
    return () => { if (pdfBlobUrl) URL.revokeObjectURL(pdfBlobUrl) }
  }, [pdfBlobUrl])

  const pdfSrc = pdfBlobUrl || (kind?.isPdf ? (attachment?.url ?? null) : null)

  const [textContent, setTextContent] = useState<string | null>(null)
  const [textLoading, setTextLoading] = useState(false)
  const [textError, setTextError] = useState<string | null>(null)
  // Preview vs. source is a remembered preference, not reset per attachment.
  const [mdView, setMdView] = usePersistedState(UI_STATE.attachments.markdownView)

  useEffect(() => {
    if (!attachment || !kind?.isText) {
      setTextContent(null)
      setTextLoading(false)
      setTextError(null)
      return
    }
    if (attachment.content) {
      try {
        const bytes = Uint8Array.from(atob(attachment.content), c => c.charCodeAt(0))
        setTextContent(new TextDecoder('utf-8').decode(bytes))
        setTextError(null)
      } catch {
        setTextContent(null)
        setTextError(t('components:attachment.decodeFailed'))
      }
      setTextLoading(false)
      return
    }
    if (attachment.url) {
      const ctrl = new AbortController()
      setTextLoading(true)
      setTextError(null)
      setTextContent(null)
      fetch(attachment.url, { signal: ctrl.signal })
        .then(r => {
          if (!r.ok) throw new Error(t('components:attachment.serverReturned', { status: r.status }))
          return r.text()
        })
        .then(text => { setTextContent(text); setTextLoading(false) })
        .catch(err => {
          if (err.name === 'AbortError') return
          setTextError(t('components:attachment.loadFailed', { message: err.message }))
          setTextLoading(false)
        })
      return () => ctrl.abort()
    }
  }, [attachment, kind])

  if (!attachment || !kind) {
    return null
  }

  const lineCount = textContent ? textContent.split('\n').length : 0
  const meta = (
    <>
      {formatFileSize(attachment.size)}
      {kind.isText && lineCount > 0 && <> · {t('components:attachment.lineCount', { count: lineCount })}</>}
    </>
  )
  const showMarkdownToggle = kind.isMarkdown && textContent != null
  const path = attachment.path
  const showFileActions = (kind.isImage || kind.isVideo) && !!path && !!(onOpenFile || onOpenFolder)

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={attachment.name}
      size="auto"
      contentClassName={styles.modal}
    >
      <div className={styles.metaBar}>
        {meta}
        {showMarkdownToggle && (
          <div className={styles.viewToggle}>
            <button
              type="button"
              className={mdView === 'preview' ? styles.viewToggleBtnActive : styles.viewToggleBtn}
              onClick={() => setMdView('preview')}
            >
              {t('components:attachment.preview')}
            </button>
            <button
              type="button"
              className={mdView === 'source' ? styles.viewToggleBtnActive : styles.viewToggleBtn}
              onClick={() => setMdView('source')}
            >
              {t('components:attachment.source')}
            </button>
          </div>
        )}
        {showFileActions && path && (
          <div className={styles.fileActions}>
            {onOpenFile && (
              <button type="button" className={styles.fileAction} onClick={() => onOpenFile(path)}>
                <ExternalLink size={13} />
                {t('components:attachment.openFile')}
              </button>
            )}
            {onOpenFolder && (
              <button type="button" className={styles.fileAction} onClick={() => onOpenFolder(path)}>
                <FolderOpen size={13} />
                {t('components:attachment.openFolder')}
              </button>
            )}
          </div>
        )}
      </div>
      <div className={styles.viewer}>
        {kind.isImage && imageSrc && (
          <img src={imageSrc} alt={attachment.name} className={styles.image} />
        )}
        {kind.isVideo && videoSrc && (
          <video
            key={videoSrc}
            src={videoSrc}
            className={styles.video}
            controls
            playsInline
            autoPlay={attachment.autoPlay}
            onLoadedMetadata={e => {
              if (attachment.startAt) e.currentTarget.currentTime = attachment.startAt
            }}
          />
        )}
        {kind.isPdf && pdfSrc && (
          <iframe src={pdfSrc} className={styles.pdf} title={attachment.name} />
        )}
        {kind.isText && (
          textLoading ? (
            <div className={styles.message}>{t('common:status.loading')}</div>
          ) : textError ? (
            <div className={styles.message}>{textError}</div>
          ) : textContent != null ? (
            showMarkdownToggle && mdView === 'preview' ? (
              <MarkdownContent content={textContent} className={styles.markdownPreview} />
            ) : (
              <pre className={styles.text}>{textContent}</pre>
            )
          ) : null
        )}
        {!kind.isImage && !kind.isVideo && !kind.isPdf && !kind.isText && (
          <div className={styles.message}>
            {t('components:attachment.previewUnavailable', {
              name: attachment.name,
              size: formatFileSize(attachment.size),
            })}
          </div>
        )}
      </div>
    </Modal>
  )
}
