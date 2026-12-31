import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, ChevronRight, Folder, FolderOpen } from 'lucide-react'
import { draftSessionApp, isDraftSession } from '../../features/agentApps/frameworkIdentity'
import { usePersistedState, useSubmenuPlacement } from '../../hooks'
import { useAppSelector } from '../../store/hooks'
import { selectSessionById } from '../../store/selectors/sessions'
import { UI_STATE } from '../../store/uiState'
import { FolderDialog } from './FolderDialog'
import chat from './Chat.module.css'
import styles from './ProjectFolderMenu.module.css'

/** How many folders of other chats the menu offers. */
const RECENT = 3
/** How much of a path a menu row has room for. */
const PATH_CHARS = 42
/** How long the submenu stays when the pointer crosses the gap to it. */
const LEAVE_MS = 180
const SIZE = { width: 300, height: 400 }

const folderName = (path: string): string => path.split(/[\\/]/).filter(Boolean).pop() ?? path

/** A path whose end can be read: that is where two folders differ. */
const pathEnd = (path: string): string => path.length > PATH_CHARS ? `…${path.slice(1 - PATH_CHARS)}` : path

/** The folder of a chat: of a new one the picked folder, which its first
 *  message fixes for the life of the chat. */
function useProjectFolder(sessionId: string) {
  const session = useAppSelector(state => selectSessionById(state, sessionId))
  const [draftFolder, setFolder] = usePersistedState(UI_STATE.chat.draftProjectFolder(sessionId))
  const picking = isDraftSession(sessionId) && !draftSessionApp(sessionId)
  return { picking, folder: picking ? draftFolder : session?.projectFolder ?? null, setFolder }
}

interface ProjectFolderMenuProps {
  /** The chat this composer belongs to (a draft's id before its first message). */
  sessionId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The user wants the folder dialog. */
  onChoose: () => void
  /** A folder was picked: the whole menu closes. */
  onDone: () => void
}

/**
 * The project folder of a chat, as a row of the "+" menu with a submenu: the
 * user's folder CraftBot works in. A new chat can pick one; later the row
 * names it. A chat without a folder, Main and an Agent App's chat have no row.
 */
export function ProjectFolderMenu({ sessionId, open, onOpenChange, onChoose, onDone }: ProjectFolderMenuProps) {
  const { t } = useTranslation('chat')
  const sessions = useAppSelector(state => state.sessions.sessions)
  const { picking, folder, setFolder } = useProjectFolder(sessionId)
  const submenu = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const leaving = useRef<ReturnType<typeof setTimeout>>()
  const placement = useSubmenuPlacement(open, submenu, SIZE)
  useEffect(() => () => clearTimeout(leaving.current), [])
  if (!picking && !folder) return null

  const recent = [...new Set(
    [...sessions]
      .sort((a, b) => b.lastActiveAt.localeCompare(a.lastActiveAt))
      .flatMap(s => s.projectFolder ? [s.projectFolder] : []),
  )].filter(path => path !== folder).slice(0, RECENT)

  const pick = (path: string | null) => {
    setFolder(path)
    onDone()
  }

  const Icon = folder ? FolderOpen : Folder
  return (
    <div
      className={chat.contextSubmenu}
      onMouseEnter={() => { clearTimeout(leaving.current); onOpenChange(true) }}
      onMouseLeave={() => { leaving.current = setTimeout(() => onOpenChange(false), LEAVE_MS) }}
      onKeyDown={event => {
        if (event.key !== 'Escape' || !open) return
        event.preventDefault()
        event.stopPropagation()
        trigger.current?.focus()
        onOpenChange(false)
      }}
    >
      <button
        ref={trigger}
        type="button"
        className={chat.plusMenuItem}
        aria-haspopup="menu"
        aria-expanded={open}
        title={folder ?? undefined}
        onClick={() => onOpenChange(true)}
        onKeyDown={event => {
          if (event.key !== 'ArrowRight') return
          event.preventDefault()
          onOpenChange(true)
          requestAnimationFrame(() => submenu.current?.querySelector('button')?.focus())
        }}
      >
        <Icon size={15} />
        <span className={styles.label}>{t('projectFolder.picker')}</span>
        {folder && <span className={styles.value}>{folderName(folder)}</span>}
        <ChevronRight size={13} className={chat.submenuArrow} />
      </button>
      {open && (
        <div ref={submenu} className={styles.menu} role="menu" aria-label={t('projectFolder.picker')} style={placement}>
          {folder && (
            <div className={`${styles.item} ${styles.current}`} title={folder}>
              <span className={styles.check}><Check size={13} /></span>
              <span className={styles.itemText}>
                <span className={styles.itemName}>{folderName(folder)}</span>
                <span className={styles.itemPath}>{pathEnd(folder)}</span>
              </span>
            </div>
          )}
          {picking ? (
            <>
              {recent.length > 0 && <div className={styles.header}>{t('projectFolder.recent')}</div>}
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
                <button type="button" role="menuitem" className={styles.item} onClick={onChoose}>
                  <span className={styles.check}><FolderOpen size={13} /></span>
                  <span className={styles.itemName}>{t('projectFolder.choose')}</span>
                </button>
                {folder && (
                  <button type="button" role="menuitem" className={styles.item} onClick={() => pick(null)}>
                    <span className={styles.check} />
                    <span className={styles.itemName}>{t('projectFolder.none')}</span>
                  </button>
                )}
              </div>
              <div className={styles.note}>{t('projectFolder.hint')}</div>
            </>
          ) : (
            <div className={styles.note}>{t('projectFolder.fixed')}</div>
          )}
        </div>
      )}
    </div>
  )
}

/** The dialog behind "Choose a folder…". It stays when the "+" menu closes. */
export function ProjectFolderDialog({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  const { folder, setFolder } = useProjectFolder(sessionId)
  return <FolderDialog start={folder} onPick={path => { setFolder(path); onClose() }} onClose={onClose} />
}
