import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowUp, ChevronRight, Folder, HardDrive, Home } from 'lucide-react'
import { getSocketClient } from '../../store/socket/socketInstance'
import { Button } from '../ui/Button'
import { IconButton } from '../ui/IconButton'
import { Modal, ModalBody, ModalFooter } from '../ui/Modal'
import styles from './FolderDialog.module.css'

interface Listing {
  path: string
  parent: string | null
  folders: { name: string; path: string }[]
  /** Folders that are not in the list: there are too many. */
  more: number
  home: string
  drives: string[]
}

type Reply = Partial<Listing> & { error?: string; requestId?: string }

/**
 * Pick a folder of the computer CraftBot runs on. The browser's own dialog
 * never tells a page the path of a folder, so CraftBot lists them.
 */
export function FolderDialog({ start, onPick, onClose }: {
  start: string | null
  onPick: (path: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation(['chat', 'common'])
  const [listing, setListing] = useState<Listing | null>(null)
  const [path, setPath] = useState(start ?? '')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const asked = useRef('')
  const listRef = useRef<HTMLDivElement>(null)
  const pathRef = useRef<HTMLInputElement>(null)

  const open = useCallback((folder: string) => {
    const client = getSocketClient()
    if (!client.isConnected) {
      setLoading(false)
      setError(t('chat:projectFolder.failed'))
      return
    }
    asked.current = crypto.randomUUID()
    setLoading(true)
    client.send('folder_browse', { path: folder, requestId: asked.current })
  }, [t])

  useEffect(() => getSocketClient().onMessage('folder_browse', data => {
    const reply = data as Reply
    if (reply.requestId !== asked.current) return
    setLoading(false)
    setError(reply.error ?? null)
    if (reply.error || !reply.path) return
    setListing(reply as Listing)
    setPath(reply.path)
    listRef.current?.scrollTo(0, 0)
  }), [])

  useEffect(() => open(start ?? ''), [open, start])

  // The end of a long path says where the user is.
  useEffect(() => {
    if (pathRef.current) pathRef.current.scrollLeft = pathRef.current.scrollWidth
  }, [listing])

  // Only a folder that is on show is picked: a typed path is opened first.
  const usable = !loading && !error && listing?.path === path
  return (
    <Modal isOpen onClose={onClose} title={t('chat:projectFolder.title')} size="md">
      <ModalBody className={styles.body}>
        <form className={styles.pathRow} onSubmit={e => { e.preventDefault(); open(path) }}>
          <IconButton
            type="button"
            icon={<Home size={16} />}
            tooltip={t('chat:projectFolder.home')}
            onClick={() => open(listing?.home ?? '')}
          />
          <IconButton
            type="button"
            icon={<ArrowUp size={16} />}
            tooltip={t('chat:projectFolder.up')}
            disabled={!listing?.parent}
            onClick={() => listing?.parent && open(listing.parent)}
          />
          <input
            ref={pathRef}
            className={styles.path}
            value={path}
            onChange={e => setPath(e.target.value)}
            aria-label={t('chat:projectFolder.path')}
            spellCheck={false}
            autoComplete="off"
          />
          <Button type="submit" variant="secondary">{t('chat:projectFolder.go')}</Button>
        </form>
        {(listing?.drives.length ?? 0) > 1 && (
          <div className={styles.drives}>
            {listing?.drives.map(drive => (
              <button key={drive} type="button" className={styles.drive} onClick={() => open(drive)}>
                <HardDrive size={13} />
                {drive}
              </button>
            ))}
          </div>
        )}
        <div className={styles.list} ref={listRef} aria-busy={loading}>
          {error ? <div className={styles.error} role="alert">{error}</div> : (
            <>
              {listing?.folders.map(folder => (
                <button key={folder.path} type="button" className={styles.folder} onClick={() => open(folder.path)}>
                  <Folder size={15} />
                  <span className={styles.folderName}>{folder.name}</span>
                  <ChevronRight size={14} />
                </button>
              ))}
              {listing && listing.folders.length === 0 && <div className={styles.empty}>{t('chat:projectFolder.empty')}</div>}
              {!listing && loading && <div className={styles.empty}>{t('chat:projectFolder.loading')}</div>}
              {!!listing?.more && <div className={styles.empty}>{t('chat:projectFolder.more', { value: listing.more })}</div>}
            </>
          )}
        </div>
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose}>{t('common:actions.cancel')}</Button>
        <Button disabled={!usable} onClick={() => listing && onPick(listing.path)}>{t('chat:projectFolder.use')}</Button>
      </ModalFooter>
    </Modal>
  )
}
