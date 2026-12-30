import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, ChevronDown, Folder, FolderOpen } from 'lucide-react'
import { draftSessionApp, isDraftSession } from '../../features/agentApps/frameworkIdentity'
import { usePersistedState } from '../../hooks'
import { useAppSelector } from '../../store/hooks'
import { selectSessionById } from '../../store/selectors/sessions'
import { UI_STATE } from '../../store/uiState'
import { FolderDialog } from './FolderDialog'
import styles from './ProjectFolderPicker.module.css'

/** How many folders of other chats the menu offers. */
const RECENT = 3
/** How much of a path a menu row has room for. */
const PATH_CHARS = 42

const folderName = (path: string): string => path.split(/[\\/]/).filter(Boolean).pop() ?? path

/** A path whose end can be read: that is where two folders differ. */
const pathEnd = (path: string): string => path.length > PATH_CHARS ? `…${path.slice(1 - PATH_CHARS)}` : path

interface ProjectFolderPickerProps {
  /** The chat this composer belongs to (a draft's id before its first message). */
  sessionId: string
  /** A narrow composer: the button shows only its icon. */
  compact?: boolean
}

/**
 * The project folder of a chat (chat input, beside "+"): the user's folder
 * CraftBot works in.
 *
 * A new chat can pick one; its first message fixes it for the life of the
 * chat. From then on the button names the folder and says that it stays.
 * A chat without a folder, Main and an Agent App's chat have no button.
 */
export function ProjectFolderPicker({ sessionId, compact = false }: ProjectFolderPickerProps) {
  const { t } = useTranslation(['chat', 'common'])
  const session = useAppSelector(state => selectSessionById(state, sessionId))
  const sessions = useAppSelector(state => state.sessions.sessions)
  const [draftFolder, setDraftFolder] = usePersistedState(UI_STATE.chat.draftProjectFolder(sessionId))
  const [open, setOpen] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const [menuHeight, setMenuHeight] = useState<number>()
  const wrapRef = useRef<HTMLDivElement>(null)

  // The menu opens upward: it scrolls when the window has no room for it.
  useLayoutEffect(() => {
    if (open && wrapRef.current) setMenuHeight(Math.max(160, wrapRef.current.getBoundingClientRect().top - 16))
  }, [open])

  useEffect(() => {
    if (!open) return
    const handler = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open])

  const picking = isDraftSession(sessionId) && !draftSessionApp(sessionId)
  const folder = picking ? draftFolder : session?.projectFolder ?? null
  if (!picking && !folder) return null

  const recent = [...new Set(
    [...sessions]
      .sort((a, b) => b.lastActiveAt.localeCompare(a.lastActiveAt))
      .flatMap(s => s.projectFolder ? [s.projectFolder] : []),
  )].filter(path => path !== folder).slice(0, RECENT)

  const pick = (path: string | null) => {
    setDraftFolder(path)
    setOpen(false)
    setChoosing(false)
  }

  const Icon = folder ? FolderOpen : Folder
  return (
    <div className={`${styles.wrap}${compact ? ` ${styles.compact}` : ''}`} ref={wrapRef}>
      <button
        type="button"
        className={`${styles.button}${folder ? ` ${styles.set}` : ''}`}
        onClick={() => setOpen(o => !o)}
        title={folder ?? t('chat:projectFolder.picker')}
        aria-label={folder ? `${t('chat:projectFolder.picker')}: ${folder}` : t('chat:projectFolder.picker')}
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <Icon size={14} />
        <span className={styles.name}>{folder ? folderName(folder) : t('chat:projectFolder.label')}</span>
        <ChevronDown size={12} />
      </button>
      {open && (
        <div className={styles.menu} role="menu" style={{ maxHeight: menuHeight }}>
          {folder && (
            <>
              <div className={styles.header}>{t('chat:projectFolder.picker')}</div>
              <div className={`${styles.item} ${styles.current}`} title={folder}>
                <span className={styles.check}><Check size={13} /></span>
                <span className={styles.itemText}>
                  <span className={styles.itemName}>{folderName(folder)}</span>
                  <span className={styles.itemPath}>{pathEnd(folder)}</span>
                </span>
              </div>
            </>
          )}
          {picking ? (
            <>
              {recent.length > 0 && <div className={styles.header}>{t('chat:projectFolder.recent')}</div>}
              {recent.map(path => (
                <button key={path} type="button" role="menuitem" className={styles.item} title={path} onClick={() => pick(path)}>
                  <span className={styles.check}><Folder size={13} /></span>
                  <span className={styles.itemText}>
                    <span className={styles.itemName}>{folderName(path)}</span>
                    <span className={styles.itemPath}>{pathEnd(path)}</span>
                  </span>
                </button>
              ))}
              <div className={styles.actions}>
                <button type="button" role="menuitem" className={styles.item} onClick={() => { setOpen(false); setChoosing(true) }}>
                  <span className={styles.check}><FolderOpen size={13} /></span>
                  <span className={styles.itemName}>{t('chat:projectFolder.choose')}</span>
                </button>
                {folder && (
                  <button type="button" role="menuitem" className={styles.item} onClick={() => pick(null)}>
                    <span className={styles.check} />
                    <span className={styles.itemName}>{t('chat:projectFolder.none')}</span>
                  </button>
                )}
              </div>
              <div className={styles.note}>{t('chat:projectFolder.hint')}</div>
            </>
          ) : (
            <div className={styles.note}>{t('chat:projectFolder.fixed')}</div>
          )}
        </div>
      )}
      {choosing && <FolderDialog start={folder} onPick={pick} onClose={() => setChoosing(false)} />}
    </div>
  )
}
