import React, { useState, useEffect, useRef, useCallback } from 'react'
import {
  Folder,
  FolderOpen,
  File,
  FileText,
  FileCode,
  FileImage,
  ChevronRight,
  ChevronDown,
  Upload,
  Download,
  RefreshCw,
  Home,
  MoreVertical,
  Trash2,
  Edit3,
  Copy,
  Scissors,
  Clipboard,
  FolderPlus,
  FilePlus,
  Check,
  AlertCircle,
  Loader2,
  ArrowLeft,
  Info,
  Search,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton, Button, Badge, ConfirmModal, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedSet, usePersistedState, useScrollRestoration } from '../../hooks'
import { formatNumber, formatDateTime, formatDate as formatLocaleDate } from '../../i18n/format'
import { UI_STATE } from '../../store/uiState'
import { MobileBar } from '../../components/layout/MobileBar'
import { useNarrowScreen } from '../../features/agentApps/appSplit'
import type { FileItem } from '../../types'
import styles from './WorkspacePage.module.css'

// ─────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────

function formatFileSize(bytes?: number): string {
  if (bytes === undefined || bytes === null) return '-'
  const oneDecimal = { minimumFractionDigits: 1, maximumFractionDigits: 1 }
  if (bytes < 1024) return `${formatNumber(bytes)} B`
  if (bytes < 1024 * 1024) return `${formatNumber(bytes / 1024, oneDecimal)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${formatNumber(bytes / (1024 * 1024), oneDecimal)} MB`
  return `${formatNumber(bytes / (1024 * 1024 * 1024), oneDecimal)} GB`
}

function formatDate(timestamp?: number): string {
  if (!timestamp) return '-'
  return formatDateTime(timestamp)
}

// The list's Modified column: date only, with a two-digit day so every date
// has the same length in the monospaced column. The details panel and the
// cell's tooltip keep the full date and time.
function formatListDate(timestamp?: number): string {
  if (!timestamp) return '-'
  return formatLocaleDate(timestamp, { year: 'numeric', month: 'short', day: '2-digit' })
}

function getFileExtension(name: string): string {
  const parts = name.split('.')
  return parts.length > 1 ? parts.pop()!.toLowerCase() : ''
}

function getFileIcon(item: FileItem) {
  if (item.type === 'directory') {
    return <Folder size={16} />
  }

  const ext = getFileExtension(item.name)
  const codeExtensions = ['js', 'ts', 'tsx', 'jsx', 'py', 'java', 'cpp', 'c', 'h', 'cs', 'go', 'rs', 'rb', 'php', 'swift', 'kt', 'scala', 'vue', 'svelte']
  const imageExtensions = ['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'ico', 'bmp']
  const textExtensions = ['txt', 'md', 'json', 'xml', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf', 'log', 'csv']

  if (codeExtensions.includes(ext)) {
    return <FileCode size={16} />
  }
  if (imageExtensions.includes(ext)) {
    return <FileImage size={16} />
  }
  if (textExtensions.includes(ext)) {
    return <FileText size={16} />
  }
  return <File size={16} />
}

function getFileBadgeVariant(item: FileItem): 'default' | 'primary' | 'success' | 'warning' | 'error' | 'info' {
  if (item.type === 'directory') return 'primary'
  const ext = getFileExtension(item.name)
  const codeExtensions = ['js', 'ts', 'tsx', 'jsx', 'py', 'java', 'cpp', 'c', 'go', 'rs']
  if (codeExtensions.includes(ext)) return 'info'
  return 'default'
}

// ─────────────────────────────────────────────────────────────────────
// Component
// ─────────────────────────────────────────────────────────────────────

export function WorkspacePage() {
  const narrow = useNarrowScreen()
  const {
    currentDirectory,
    files,
    loading,
    error,
    selectedFile,
    fileContent,
    fileIsBinary,
    navigateTo,
    refresh,
    selectFile,
    readFile,
    createFile,
    deleteFile,
    renameFile,
    batchDelete,
    moveFile,
    copyFile,
    uploadFile,
    downloadFile,
    listDirectory,
    loadMore,
    setSearch,
    total,
    hasMore,
    loadingMore,
    search,
  } = useWorkspace()

  const { t } = useTranslation(['workspace', 'common'])
  const { showToast } = useToast()
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // Selection state (checked paths are remembered for the browser session)
  const [selectedFiles, setSelectedFiles] = usePersistedSet(UI_STATE.workspace.selectedPaths)
  const [lastSelectedIndex, setLastSelectedIndex] = useState<number>(-1)

  // Upload progress: filename → 0–100
  const [uploadProgress, setUploadProgress] = useState<Record<string, number>>({})

  // UI state
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; file: FileItem } | null>(null)
  const [emptySpaceMenu, setEmptySpaceMenu] = useState<{ x: number; y: number } | null>(null)
  const [showCreateDialog, setShowCreateDialog] = useState<'file' | 'directory' | null>(null)
  const [createName, setCreateName] = useState('')
  const [editingFile, setEditingFile] = useState<string | null>(null)
  const [editName, setEditName] = useState('')
  const [editExt, setEditExt] = useState('')  // locked file extension during rename
  const [clipboard, setClipboard] = useState<{ action: 'copy' | 'cut'; paths: string[] } | null>(null)
  const [showPreviewContent, setShowPreviewContent] = useState(false)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [mobileShowPreview, setMobileShowPreview] = usePersistedState(UI_STATE.workspace.mobileShowPreview)

  // Refs
  const fileInputRef = useRef<HTMLInputElement>(null)
  const createInputRef = useRef<HTMLInputElement>(null)
  const editInputRef = useRef<HTMLInputElement>(null)
  const searchDebounceRef = useRef<number | null>(null)
  const fileListBodyRef = useRef<HTMLDivElement>(null)

  // Scroll position per directory, restored once the list has (re)loaded.
  useScrollRestoration(UI_STATE.workspace.fileListScrollTop(currentDirectory), fileListBodyRef, !loading)

  // Search handler with debounce
  const handleSearchChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const query = e.target.value
    if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    searchDebounceRef.current = window.setTimeout(() => {
      setSearch(query)
    }, 300)
  }, [setSearch])

  // ─────────────────────────────────────────────────────────────────────
  // Effects
  // ─────────────────────────────────────────────────────────────────────

  // Close context menus on click outside
  useEffect(() => {
    const handleClick = () => {
      setContextMenu(null)
      setEmptySpaceMenu(null)
    }
    window.addEventListener('click', handleClick)
    return () => window.removeEventListener('click', handleClick)
  }, [])

  // Focus create input when dialog opens
  useEffect(() => {
    if (showCreateDialog && createInputRef.current) {
      createInputRef.current.focus()
    }
  }, [showCreateDialog])

  // Focus edit input when editing
  useEffect(() => {
    if (editingFile && editInputRef.current) {
      editInputRef.current.focus()
      editInputRef.current.select()
    }
  }, [editingFile])

  // Clear selection when the directory changes — but not on mount, where a
  // restored selection belongs to the directory still being shown.
  const shownDirectoryRef = useRef(currentDirectory)
  useEffect(() => {
    if (shownDirectoryRef.current === currentDirectory) return
    shownDirectoryRef.current = currentDirectory
    setSelectedFiles(new Set())
    setLastSelectedIndex(-1)
  }, [currentDirectory, setSelectedFiles])

  // Bulk actions must only ever touch files the user can see. Once the list
  // has loaded, drop remembered checks for paths it doesn't contain — e.g. a
  // reload reset the folder to the root, or a file was removed elsewhere.
  // Skipped while searching, where checked non-matches are hidden on purpose.
  useEffect(() => {
    if (loading || search) return
    const listed = new Set(files.map(f => f.path))
    const kept = Array.from(selectedFiles).filter(path => listed.has(path))
    if (kept.length !== selectedFiles.size) setSelectedFiles(new Set(kept))
  }, [files, loading, search, selectedFiles, setSelectedFiles])

  // Load file content when selected
  useEffect(() => {
    if (selectedFile && selectedFile.type === 'file') {
      setPreviewLoading(true)
      readFile(selectedFile.path).finally(() => {
        setPreviewLoading(false)
        setShowPreviewContent(true)
      })
    } else {
      setShowPreviewContent(false)
    }
  }, [selectedFile, readFile])

  // Keep a ref to the latest refresh function so interval always uses current directory
  const refreshRef = useRef(refresh)
  useEffect(() => {
    refreshRef.current = refresh
  }, [refresh])

  // Auto-refresh: refresh on mount (tab switch) and every 30 seconds
  // This preserves the current directory - only refreshes file list in place
  useEffect(() => {
    // Refresh immediately when user switches to Workspace tab
    refreshRef.current()

    // Set up 30-second auto-refresh interval
    const intervalId = setInterval(() => {
      refreshRef.current()
    }, 30000)

    // Cleanup interval on unmount
    return () => {
      clearInterval(intervalId)
    }
  }, [])

  // ─────────────────────────────────────────────────────────────────────
  // Handlers
  // ─────────────────────────────────────────────────────────────────────

  // Check if we're on mobile (touch device or narrow viewport)
  const isMobile = useCallback(() => {
    return window.innerWidth <= 768 || 'ontouchstart' in window
  }, [])

  const handleFileClick = useCallback((file: FileItem, index: number, e: React.MouseEvent) => {
    // Shift + click for range select (only affects checkboxes)
    if (e.shiftKey && lastSelectedIndex >= 0) {
      const start = Math.min(lastSelectedIndex, index)
      const end = Math.max(lastSelectedIndex, index)
      const paths = files.slice(start, end + 1).map(f => f.path)
      setSelectedFiles(new Set(paths))
    }
    // Normal click
    else {
      setLastSelectedIndex(index)
      selectFile(file)

      // On mobile: directories navigate on single tap, files show preview
      // On desktop: just select (double-click to navigate)
      if (isMobile()) {
        if (file.type === 'directory') {
          navigateTo(file.path)
        } else {
          setMobileShowPreview(true)
        }
      }
    }
  }, [files, lastSelectedIndex, selectFile, isMobile, navigateTo])

  const handleMobilePreviewBack = useCallback(() => {
    setMobileShowPreview(false)
  }, [])

  // Show preview panel for a file (used by mobile preview button)
  const handleShowPreview = useCallback((file: FileItem, e: React.MouseEvent) => {
    e.stopPropagation()
    selectFile(file)
    setMobileShowPreview(true)
  }, [selectFile])

  const handleCheckboxChange = useCallback((file: FileItem, index: number, e: React.MouseEvent) => {
    e.stopPropagation()
    setSelectedFiles(prev => {
      const next = new Set(prev)
      if (next.has(file.path)) {
        next.delete(file.path)
      } else {
        next.add(file.path)
      }
      return next
    })
    setLastSelectedIndex(index)
  }, [])

  const handleFileDoubleClick = useCallback((file: FileItem) => {
    if (file.type === 'directory') {
      navigateTo(file.path)
    }
  }, [navigateTo])

  const handleContextMenu = useCallback((e: React.MouseEvent, file: FileItem) => {
    e.preventDefault()
    e.stopPropagation()
    setContextMenu({ x: e.clientX, y: e.clientY, file })
    setEmptySpaceMenu(null)
  }, [])

  const handleEmptySpaceContextMenu = useCallback((e: React.MouseEvent) => {
    e.preventDefault()
    setEmptySpaceMenu({ x: e.clientX, y: e.clientY })
    setContextMenu(null)
  }, [])

  const handleNavigateUp = useCallback(() => {
    if (!currentDirectory) return
    const parts = currentDirectory.split('/')
    parts.pop()
    navigateTo(parts.join('/'))
  }, [currentDirectory, navigateTo])

  const handleCreateSubmit = useCallback(async () => {
    if (!createName.trim() || !showCreateDialog) return

    const path = currentDirectory ? `${currentDirectory}/${createName}` : createName
    const result = await createFile(path, showCreateDialog)

    if (result.success) {
      setShowCreateDialog(null)
      setCreateName('')
    } else {
      const fallback = showCreateDialog === 'directory'
        ? t('workspace:files.createFolderFailed')
        : t('workspace:files.createFileFailed')
      showToast('error', result.error ?? fallback)
    }
  }, [createName, showCreateDialog, currentDirectory, createFile, showToast, t])

  const handleRenameSubmit = useCallback(async () => {
    if (!editingFile || !editName.trim()) return

    const fullName = editExt ? `${editName}${editExt}` : editName
    const result = await renameFile(editingFile, fullName)

    if (result.success) {
      setEditingFile(null)
      setEditName('')
      setEditExt('')
    } else {
      showToast('error', result.error ?? t('workspace:files.renameFailed'))
    }
  }, [editingFile, editName, editExt, renameFile, showToast, t])

  const handleDelete = useCallback((paths: string[]) => {
    if (paths.length === 0) return

    const isSingle = paths.length === 1
    const singleName = isSingle ? paths[0].split('/').pop() : ''

    confirm({
      title: t('workspace:files.deleteTitle', { count: paths.length }),
      message: isSingle
        ? t('workspace:files.deleteConfirmNamed', { name: singleName })
        : t('workspace:files.deleteConfirmCount', { count: paths.length }),
      confirmText: t('common:actions.delete'),
      variant: 'danger',
    }, async () => {
      if (isSingle) {
        const response = await deleteFile(paths[0])
        if (!response.success) {
          showToast('error', t('workspace:files.deleteFailedNamed', {
            name: singleName,
            error: response.error ?? t('common:status.unknownError'),
          }))
        }
      } else {
        const response = await batchDelete(paths)
        const failed = response.results.filter(r => !r.success)
        if (failed.length > 0) {
          const firstError = failed[0].error ?? t('common:status.unknownError')
          const succeeded = response.results.length - failed.length
          const message = succeeded === 0
            ? t('workspace:files.deleteFailedCount', { count: failed.length, error: firstError })
            : t('workspace:files.deletePartial', {
                succeeded: formatNumber(succeeded),
                total: formatNumber(response.results.length),
                failed: formatNumber(failed.length),
                error: firstError,
              })
          showToast('error', message)
        }
      }

      setSelectedFiles(new Set())
    })
  }, [deleteFile, batchDelete, showToast, confirm, t])

  const handleCopy = useCallback((paths: string[]) => {
    setClipboard({ action: 'copy', paths })
  }, [])

  const handleCut = useCallback((paths: string[]) => {
    setClipboard({ action: 'cut', paths })
  }, [])

  const handlePaste = useCallback(async (targetDirectory?: string) => {
    if (!clipboard) return

    const destDir = targetDirectory ?? currentDirectory

    // Get existing files in destination directory
    const existingFiles = await listDirectory(destDir)
    const existingNames = new Set(existingFiles.map(f => f.name.toLowerCase()))

    // Helper to generate unique filename
    const getUniqueFileName = (originalName: string): string => {
      if (!existingNames.has(originalName.toLowerCase())) {
        return originalName
      }

      // Split name and extension
      const lastDot = originalName.lastIndexOf('.')
      const hasExtension = lastDot > 0
      const baseName = hasExtension ? originalName.slice(0, lastDot) : originalName
      const extension = hasExtension ? originalName.slice(lastDot) : ''

      // Try adding _copy suffix
      let newName = `${baseName}_copy${extension}`
      let counter = 2

      while (existingNames.has(newName.toLowerCase())) {
        newName = `${baseName}_copy${counter}${extension}`
        counter++
      }

      return newName
    }

    for (const srcPath of clipboard.paths) {
      // Extract filename from source path
      const originalFileName = srcPath.split(/[/\\]/).pop() || ''
      const fileName = getUniqueFileName(originalFileName)
      const destPath = destDir ? `${destDir}/${fileName}` : fileName

      // Add to existing names to handle multiple files with same name
      existingNames.add(fileName.toLowerCase())

      if (clipboard.action === 'copy') {
        await copyFile(srcPath, destPath)
      } else {
        await moveFile(srcPath, destPath)
      }
    }

    await refresh()

    // Clear clipboard only for cut operations (move)
    if (clipboard.action === 'cut') {
      setClipboard(null)
    }
  }, [clipboard, currentDirectory, copyFile, moveFile, refresh, listDirectory])

  const handleUpload = useCallback(async (uploadFiles: FileList) => {
    const MAX_UPLOAD_BYTES = 200 * 1024 * 1024
    for (const file of Array.from(uploadFiles)) {
      if (file.size > MAX_UPLOAD_BYTES) {
        showToast('error', t('workspace:upload.tooLarge', { name: file.name, size: formatFileSize(file.size) }))
        continue
      }
      const path = currentDirectory ? `${currentDirectory}/${file.name}` : file.name
      setUploadProgress(prev => ({ ...prev, [file.name]: 0 }))
      try {
        await uploadFile(path, file, (pct) =>
          setUploadProgress(prev => ({ ...prev, [file.name]: pct }))
        )
      } catch (e) {
        showToast('error', t('workspace:upload.failed', { name: file.name, error: (e as Error).message }))
      } finally {
        setUploadProgress(prev => {
          const next = { ...prev }
          delete next[file.name]
          return next
        })
      }
    }
    await refresh()
  }, [currentDirectory, uploadFile, refresh, showToast, t])

  const handleDownload = useCallback(async (path: string, fileName: string) => {
    const blob = await downloadFile(path)
    if (blob) {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = fileName
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    }
  }, [downloadFile])

  const handleBatchDownload = useCallback(async () => {
    for (const path of selectedFiles) {
      const file = files.find(f => f.path === path)
      if (file && file.type === 'file') {
        await handleDownload(file.path, file.name)
      }
    }
  }, [selectedFiles, files, handleDownload])

  // ─────────────────────────────────────────────────────────────────────
  // Render Helpers
  // ─────────────────────────────────────────────────────────────────────

  const pathParts = currentDirectory.split('/').filter(Boolean)

  const renderBreadcrumb = () => (
    <div className={styles.breadcrumb}>
      <button
        className={`${styles.breadcrumbItem} ${styles.breadcrumbRoot}`}
        onClick={() => navigateTo('')}
        title={t('workspace:files.home')}
      >
        <Home size={14} />
        {t('workspace:files.breadcrumbRoot')}
      </button>
      {pathParts.map((part, index) => (
        <React.Fragment key={index}>
          <ChevronRight size={14} className={styles.separator} />
          <button
            className={styles.breadcrumbItem}
            onClick={() => {
              const newPath = pathParts.slice(0, index + 1).join('/')
              navigateTo(newPath)
            }}
          >
            {part}
          </button>
        </React.Fragment>
      ))}
    </div>
  )

  const renderFileItem = (file: FileItem, index: number) => {
    const isSelected = selectedFiles.has(file.path)
    const isEditing = editingFile === file.path

    return (
      <div
        key={file.path}
        className={`${styles.fileItem} ${isSelected ? styles.selected : ''} ${
          selectedFile?.path === file.path ? styles.focused : ''
        } ${contextMenu?.file.path === file.path ? styles.menuOpen : ''} ${
          file.name.startsWith('.') ? styles.dotfile : ''
        }`}
        onClick={(e) => handleFileClick(file, index, e)}
        onDoubleClick={() => handleFileDoubleClick(file)}
        onContextMenu={(e) => handleContextMenu(e, file)}
      >
        <div
          className={styles.fileCheckbox}
          onClick={(e) => handleCheckboxChange(file, index, e)}
        >
          <input
            type="checkbox"
            checked={isSelected}
            readOnly
          />
        </div>
        <div className={styles.fileName}>
          <span className={styles.fileIcon}>{getFileIcon(file)}</span>
          {isEditing ? (
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              <input
                ref={editInputRef}
                type="text"
                className={styles.editInput}
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') handleRenameSubmit()
                  if (e.key === 'Escape') {
                    setEditingFile(null)
                    setEditName('')
                    setEditExt('')
                  }
                }}
                onBlur={() => {
                  setEditingFile(null)
                  setEditName('')
                  setEditExt('')
                }}
                onClick={(e) => e.stopPropagation()}
              />
              {editExt && <span style={{ opacity: 0.5, fontSize: 'inherit', pointerEvents: 'none' }}>{editExt}</span>}
            </span>
          ) : (
            <span className={styles.fileNameText}>
              {file.name}
            </span>
          )}
        </div>
        <span className={styles.fileSize}>
          {file.type === 'directory' ? '-' : formatFileSize(file.size)}
        </span>
        <span className={styles.fileModified} title={formatDate(file.modified)}>
          {formatListDate(file.modified)}
        </span>
        <div className={styles.fileActions}>
          {/* Mobile preview button */}
          <IconButton
            icon={<Info size={14} />}
            size="sm"
            className={styles.mobilePreviewBtn}
            tooltip={t('workspace:files.viewDetails')}
            onClick={(e) => handleShowPreview(file, e)}
          />
          <IconButton
            icon={<MoreVertical size={14} />}
            size="sm"
            onClick={(e) => {
              e.stopPropagation()
              handleContextMenu(e as unknown as React.MouseEvent, file)
            }}
          />
        </div>
      </div>
    )
  }

  const renderContextMenu = () => {
    if (!contextMenu) return null

    const { x, y, file } = contextMenu
    const isDirectory = file.type === 'directory'

    // Calculate position to keep menu within viewport
    const menuWidth = 160
    const menuHeight = isDirectory ? 140 : 180 // Approximate height
    const viewportWidth = window.innerWidth
    const viewportHeight = window.innerHeight

    // Adjust x position if menu would overflow right edge
    let adjustedX = x
    if (x + menuWidth > viewportWidth - 16) {
      adjustedX = viewportWidth - menuWidth - 16
    }
    // Ensure minimum left position
    if (adjustedX < 16) {
      adjustedX = 16
    }

    // Adjust y position if menu would overflow bottom edge
    let adjustedY = y
    if (y + menuHeight > viewportHeight - 16) {
      adjustedY = viewportHeight - menuHeight - 16
    }
    // Ensure minimum top position
    if (adjustedY < 16) {
      adjustedY = 16
    }

    return (
      <div
        className={styles.contextMenu}
        style={{ left: adjustedX, top: adjustedY }}
        onClick={(e) => e.stopPropagation()}
      >
        {!isDirectory && (
          <button
            className={styles.contextMenuItem}
            onClick={() => {
              handleDownload(file.path, file.name)
              setContextMenu(null)
            }}
          >
            <Download size={14} />
            <span>{t('common:actions.download')}</span>
          </button>
        )}
        <button
          className={styles.contextMenuItem}
          onClick={() => {
            setEditingFile(file.path)
            if (file.type !== 'directory') {
              const lastDot = file.name.lastIndexOf('.')
              if (lastDot > 0) {
                setEditName(file.name.substring(0, lastDot))
                setEditExt(file.name.substring(lastDot))
              } else {
                setEditName(file.name)
                setEditExt('')
              }
            } else {
              setEditName(file.name)
              setEditExt('')
            }
            setContextMenu(null)
          }}
        >
          <Edit3 size={14} />
          <span>{t('common:actions.rename')}</span>
        </button>
        <button
          className={styles.contextMenuItem}
          onClick={() => {
            handleCopy([file.path])
            setContextMenu(null)
          }}
        >
          <Copy size={14} />
          <span>{t('common:actions.copy')}</span>
        </button>
        <button
          className={styles.contextMenuItem}
          onClick={() => {
            handleCut([file.path])
            setContextMenu(null)
          }}
        >
          <Scissors size={14} />
          <span>{t('workspace:actions.cut')}</span>
        </button>
        {clipboard && isDirectory && (
          <button
            className={styles.contextMenuItem}
            onClick={() => {
              handlePaste(file.path)
              setContextMenu(null)
            }}
          >
            <Clipboard size={14} />
            <span>{t('workspace:actions.pasteHere')}</span>
          </button>
        )}
        <div className={styles.contextMenuDivider} />
        <button
          className={`${styles.contextMenuItem} ${styles.danger}`}
          onClick={() => {
            handleDelete([file.path])
            setContextMenu(null)
          }}
        >
          <Trash2 size={14} />
          <span>{t('common:actions.delete')}</span>
        </button>
      </div>
    )
  }

  const renderEmptySpaceMenu = () => {
    if (!emptySpaceMenu) return null

    // Adjust position to stay within viewport
    const menuWidth = 160
    const menuHeight = clipboard ? 120 : 80
    const viewportWidth = window.innerWidth
    const viewportHeight = window.innerHeight

    const adjustedX = emptySpaceMenu.x + menuWidth > viewportWidth
      ? viewportWidth - menuWidth - 10
      : emptySpaceMenu.x
    const adjustedY = emptySpaceMenu.y + menuHeight > viewportHeight
      ? viewportHeight - menuHeight - 10
      : emptySpaceMenu.y

    return (
      <div
        className={styles.contextMenu}
        style={{ left: adjustedX, top: adjustedY }}
        onClick={(e) => e.stopPropagation()}
      >
        <button
          className={styles.contextMenuItem}
          onClick={() => {
            setShowCreateDialog('file')
            setEmptySpaceMenu(null)
          }}
        >
          <FilePlus size={14} />
          <span>{t('workspace:actions.newFile')}</span>
        </button>
        <button
          className={styles.contextMenuItem}
          onClick={() => {
            setShowCreateDialog('directory')
            setEmptySpaceMenu(null)
          }}
        >
          <FolderPlus size={14} />
          <span>{t('workspace:actions.newFolder')}</span>
        </button>
        {clipboard && (
          <>
            <div className={styles.contextMenuDivider} />
            <button
              className={styles.contextMenuItem}
              onClick={() => {
                handlePaste()
                setEmptySpaceMenu(null)
              }}
            >
              <Clipboard size={14} />
              <span>{t('workspace:actions.pasteCount', { count: clipboard.paths.length })}</span>
            </button>
          </>
        )}
      </div>
    )
  }

  const renderCreateDialog = () => {
    return (
      <Modal
        isOpen={showCreateDialog !== null}
        onClose={() => setShowCreateDialog(null)}
        title={showCreateDialog === 'directory'
          ? t('workspace:files.createFolderTitle')
          : t('workspace:files.createFileTitle')}
        size="sm"
      >
        <ModalBody>
          <input
            ref={createInputRef}
            type="text"
            className={styles.dialogInput}
            placeholder={showCreateDialog === 'directory'
              ? t('workspace:files.createFolderPlaceholder')
              : t('workspace:files.createFilePlaceholder')}
            value={createName}
            onChange={(e) => setCreateName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleCreateSubmit()
            }}
          />
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" size="sm" onClick={() => setShowCreateDialog(null)}>
            {t('common:actions.cancel')}
          </Button>
          <Button variant="primary" size="sm" onClick={handleCreateSubmit}>
            {t('common:actions.create')}
          </Button>
        </ModalFooter>
      </Modal>
    )
  }

  const renderPreviewPanel = () => {
    if (!selectedFile) {
      return (
        <div className={styles.emptyPreview}>
          <FolderOpen size={32} />
          <p>{t('workspace:files.previewEmpty')}</p>
        </div>
      )
    }

    return (
      <>
        <div className={styles.previewHeader}>
          <div className={styles.previewIcon}>
            {getFileIcon(selectedFile)}
          </div>
          <div className={styles.previewInfo}>
            <h3>{selectedFile.name}</h3>
            <p>{selectedFile.path}</p>
          </div>
        </div>
        <div className={styles.previewContent}>
          <dl className={styles.previewDetails}>
            <dt>{t('workspace:files.detailType')}</dt>
            <dd>
              <Badge variant={getFileBadgeVariant(selectedFile)}>
                {selectedFile.type === 'directory' ? t('workspace:files.typeDirectory') : getFileExtension(selectedFile.name).toUpperCase() || t('workspace:files.typeFile')}
              </Badge>
            </dd>
            <dt>{t('workspace:files.detailSize')}</dt>
            <dd>{formatFileSize(selectedFile.size)}</dd>
            <dt>{t('workspace:files.detailModified')}</dt>
            <dd>{formatDate(selectedFile.modified)}</dd>
          </dl>

          {selectedFile.type === 'file' && showPreviewContent && (
            <div className={styles.filePreview}>
              <div className={styles.filePreviewHeader}>
                <span>{t('workspace:files.preview')}</span>
              </div>
              {previewLoading ? (
                <div className={styles.previewLoading}>
                  <Loader2 size={20} className={styles.spinner} />
                  <span>{t('common:status.loading')}</span>
                </div>
              ) : fileIsBinary ? (
                <div className={styles.previewBinary}>
                  <AlertCircle size={20} />
                  <span>{t('workspace:files.binaryPreview')}</span>
                </div>
              ) : fileContent ? (
                <pre className={styles.previewCode}>{fileContent.slice(0, 5000)}</pre>
              ) : (
                <div className={styles.previewEmpty}>{t('workspace:files.emptyFile')}</div>
              )}
            </div>
          )}
        </div>
        <div className={styles.previewActions}>
          {selectedFile.type === 'file' && (
            <Button
              variant="secondary"
              size="sm"
              fullWidth
              icon={<Download size={14} />}
              onClick={() => handleDownload(selectedFile.path, selectedFile.name)}
            >
              {t('common:actions.download')}
            </Button>
          )}
          <Button
            variant="danger"
            size="sm"
            fullWidth
            icon={<Trash2 size={14} />}
            onClick={() => handleDelete([selectedFile.path])}
          >
            {t('common:actions.delete')}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            fullWidth
            icon={<Edit3 size={14} />}
            onClick={() => {
              setEditingFile(selectedFile.path)
              if (selectedFile.type !== 'directory') {
                const lastDot = selectedFile.name.lastIndexOf('.')
                if (lastDot > 0) {
                  setEditName(selectedFile.name.substring(0, lastDot))
                  setEditExt(selectedFile.name.substring(lastDot))
                } else {
                  setEditName(selectedFile.name)
                  setEditExt('')
                }
              } else {
                setEditName(selectedFile.name)
                setEditExt('')
              }
            }}
          >
            {t('common:actions.rename')}
          </Button>
        </div>
      </>
    )
  }

  // ─────────────────────────────────────────────────────────────────────
  // Main Render
  // ─────────────────────────────────────────────────────────────────────

  const toolbar = (
    <>
      <div className={styles.toolbarLeft}>
        {currentDirectory && (
          <IconButton
            icon={<ChevronDown size={16} style={{ transform: 'rotate(90deg)' }} />}
            tooltip={t('workspace:files.goUp')}
            onClick={handleNavigateUp}
          />
        )}
        {renderBreadcrumb()}
      </div>
      <div className={styles.toolbarRight}>
        <IconButton
          icon={loading ? <Loader2 size={16} className={styles.spinner} /> : <RefreshCw size={16} />}
          tooltip={t('common:actions.refresh')}
          onClick={() => refresh()}
        />
        <IconButton
          icon={<FolderPlus size={16} />}
          tooltip={t('workspace:actions.newFolder')}
          onClick={() => setShowCreateDialog('directory')}
          className={styles.mobileOnly}
        />
        <Button
          icon={<FolderPlus size={14} />}
          variant="secondary"
          size="md"
          onClick={() => setShowCreateDialog('directory')}
          className={styles.desktopOnly}
        >
          {t('workspace:actions.newFolder')}
        </Button>
        <IconButton
          icon={<FilePlus size={16} />}
          tooltip={t('workspace:actions.newFile')}
          onClick={() => setShowCreateDialog('file')}
          className={styles.mobileOnly}
        />
        <Button
          icon={<FilePlus size={14} />}
          variant="secondary"
          size="md"
          onClick={() => setShowCreateDialog('file')}
          className={styles.desktopOnly}
        >
          {t('workspace:actions.newFile')}
        </Button>
        <IconButton
          icon={<Upload size={16} />}
          tooltip={t('common:actions.upload')}
          onClick={() => fileInputRef.current?.click()}
          className={styles.mobileOnly}
        />
        <Button
          icon={<Upload size={14} />}
          variant="secondary"
          size="md"
          onClick={() => fileInputRef.current?.click()}
          className={styles.desktopOnly}
        >
          {t('common:actions.upload')}
        </Button>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          style={{ display: 'none' }}
          onChange={(e) => {
            if (e.target.files) {
              handleUpload(e.target.files)
              e.target.value = ''
            }
          }}
        />
      </div>
    </>
  )

  return (
    <div className={styles.workspacePage}>
      {/* Toolbar: in the top bar on a narrow screen */}
      {narrow ? <MobileBar>{toolbar}</MobileBar> : <div className={styles.toolbar}>{toolbar}</div>}

      {/* Upload Progress */}
      {Object.keys(uploadProgress).length > 0 && (
        <div className={styles.uploadProgressSection}>
          {Object.entries(uploadProgress).map(([name, pct]) => (
            <div key={name} className={styles.uploadProgressItem}>
              <span className={styles.uploadFileName}>{name}</span>
              <div className={styles.uploadProgressTrack}>
                <div className={styles.uploadProgressFill} style={{ width: `${pct}%` }} />
              </div>
              <span className={styles.uploadProgressPct}>{pct}%</span>
            </div>
          ))}
        </div>
      )}

      {/* Batch Actions Bar */}
      {selectedFiles.size > 1 && (
        <div className={styles.batchBar}>
          <span className={styles.batchCount}>
            <Check size={14} />
            {t('workspace:files.selectedCount', { count: selectedFiles.size })}
          </span>
          <div className={styles.batchActions}>
            <Button
              icon={<Download size={14} />}
              variant="secondary"
              size="sm"
              onClick={handleBatchDownload}
            >
              {t('common:actions.download')}
            </Button>
            <Button
              icon={<Trash2 size={14} />}
              variant="danger"
              size="sm"
              onClick={() => handleDelete(Array.from(selectedFiles))}
            >
              {t('common:actions.delete')}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setSelectedFiles(new Set())}
            >
              {t('common:actions.clear')}
            </Button>
          </div>
        </div>
      )}

      {/* Main Content */}
      <div className={styles.content}>
        {/* File List */}
        <div className={`${styles.fileList} ${mobileShowPreview ? styles.mobileHidden : ''}`}>
          {/* Search bar */}
          <div className={styles.fileSearchBar}>
            <Search size={14} />
            {/* Uncontrolled for the debounce. Keyed by directory: navigating
                clears the search in the store, and the box must follow. */}
            <input
              key={currentDirectory}
              type="text"
              placeholder={t('workspace:files.searchPlaceholder')}
              defaultValue={search}
              onChange={handleSearchChange}
              className={styles.fileSearchInput}
            />
            {total > 0 && (
              <span className={styles.fileCount}>
                {t('workspace:files.countOfTotal', { shown: formatNumber(files.length), total: formatNumber(total) })}
              </span>
            )}
          </div>
          <div className={styles.fileListHeader}>
            <span className={styles.colCheckbox}>
              <input
                type="checkbox"
                checked={files.length > 0 && selectedFiles.size === files.length}
                onChange={(e) => {
                  if (e.target.checked) {
                    setSelectedFiles(new Set(files.map(f => f.path)))
                  } else {
                    setSelectedFiles(new Set())
                  }
                }}
              />
            </span>
            <span className={styles.colName}>{t('workspace:files.columnName')}</span>
            <span className={styles.colSize}>{t('workspace:files.columnSize')}</span>
            <span className={styles.colModified}>{t('workspace:files.columnModified')}</span>
            <span className={styles.colActions}></span>
          </div>
          <div ref={fileListBodyRef} className={styles.fileListBody} onContextMenu={handleEmptySpaceContextMenu}>
            {loading && files.length === 0 ? (
              <div className={styles.loadingState}>
                <Loader2 size={24} className={styles.spinner} />
                <span>{t('workspace:files.loadingFiles')}</span>
              </div>
            ) : error ? (
              <div className={styles.errorState}>
                <AlertCircle size={24} />
                <span>{error}</span>
                <Button variant="secondary" size="sm" onClick={() => refresh()}>
                  {t('common:actions.retry')}
                </Button>
              </div>
            ) : files.length === 0 ? (
              <div className={styles.emptyState}>
                <FolderOpen size={32} />
                <span>{t('workspace:files.emptyFolder')}</span>
                <div className={styles.emptyActions}>
                  <Button
                    icon={<FolderPlus size={14} />}
                    variant="secondary"
                    size="sm"
                    onClick={() => setShowCreateDialog('directory')}
                  >
                    {t('workspace:actions.newFolder')}
                  </Button>
                  <Button
                    icon={<Upload size={14} />}
                    variant="secondary"
                    size="sm"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {t('common:actions.upload')}
                  </Button>
                </div>
              </div>
            ) : (
              <>
                {files.map((file, index) => renderFileItem(file, index))}
                {hasMore && (
                  <div className={styles.loadMoreContainer}>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={loadMore}
                      disabled={loadingMore}
                      icon={loadingMore ? <Loader2 size={14} className={styles.spinner} /> : undefined}
                    >
                      {loadingMore
                        ? t('common:status.loading')
                        : t('workspace:files.loadMore', { shown: formatNumber(files.length), total: formatNumber(total) })}
                    </Button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        {/* Preview Panel */}
        <div className={`${styles.previewPanel} ${mobileShowPreview ? styles.mobileVisible : ''}`}>
          {/* Mobile back button */}
          <div className={styles.mobilePreviewHeader}>
            <IconButton
              icon={<ArrowLeft size={18} />}
              variant="ghost"
              onClick={handleMobilePreviewBack}
              tooltip={t('workspace:files.backToFiles')}
            />
            <span>{t('workspace:files.fileDetails')}</span>
          </div>
          {renderPreviewPanel()}
        </div>
      </div>

      {/* Status Bar */}
      <div className={styles.statusBar}>
        <span>{t('workspace:files.itemCount', { count: files.length })}</span>
        {selectedFiles.size > 0 && (
          <span>{t('workspace:files.selectedCount', { count: selectedFiles.size })}</span>
        )}
        {clipboard && (
          <span className={styles.clipboardStatus}>
            {t('workspace:files.clipboardStatus', {
              count: clipboard.paths.length,
              action: clipboard.action === 'cut'
                ? t('workspace:files.clipboardActionCut')
                : t('workspace:files.clipboardActionCopy'),
            })}
          </span>
        )}
      </div>

      {/* Context Menu */}
      {renderContextMenu()}
      {renderEmptySpaceMenu()}

      {/* Create Dialog */}
      {renderCreateDialog()}

      {/* Confirm Modal */}
      <ConfirmModal {...confirmModalProps} />
    </div>
  )
}
