import React, { useRef, useState, type CSSProperties } from 'react'
import { FileText, Image, File, FolderOpen, ExternalLink, Maximize2, Play } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from './IconButton'
import type { Attachment } from '../../types'
import styles from './AttachmentDisplay.module.css'

/** Where a video was when its viewer was asked for, so the viewer carries
 *  on from there. */
export interface PreviewPlayback {
  startAt: number
  autoPlay: boolean
}

interface AttachmentDisplayProps {
  attachments: Attachment[]
  onOpenFile?: (path: string) => void
  onOpenFolder?: (path: string) => void
  onPreview?: (attachment: Attachment, playback?: PreviewPlayback) => void
}

// Helper to format file size
function formatFileSize(bytes: number): string {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i]
}

// Helper to determine if file is an image
function isImageType(type: string): boolean {
  return type.startsWith('image/')
}

function isVideoType(type: string): boolean {
  return type.startsWith('video/')
}

// Helper to get file icon based on type
function getFileIcon(type: string): React.ReactNode {
  if (isImageType(type)) {
    return <Image size={20} />
  }
  if (type.includes('pdf') || type.includes('document') || type.includes('text')) {
    return <FileText size={20} />
  }
  return <File size={20} />
}

/** 75 -> "1:15", 3725 -> "1:02:05". */
function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const s = String(total % 60).padStart(2, '0')
  const m = Math.floor(total / 60) % 60
  const h = Math.floor(total / 3600)
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`
}

// ─────────────────────────────────────────────────────────────────────
// Pictures and videos: shown whole, as a tile in the message
// ─────────────────────────────────────────────────────────────────────

/** A row of pictures and videos is as wide as the message's other
 *  attachments. With nothing wider in the message, the row is this tall. */
const ROW_HEIGHT = 220
/** A row stretched by a wider message grows taller with it, up to this. A
 *  picture too tall for that is shown whole in the middle of its tile. */
const ROW_MAX_HEIGHT = 420
/** A small picture is enlarged to reach the row's width, up to this many
 *  times its own size. */
const MAX_ENLARGE = 2
/** A tiny picture still gets a tile this tall, so it stays easy to click. */
const TILE_MIN = 64
/** The widest and the narrowest shape a tile takes. A picture beyond them is
 *  shown whole inside the tile. */
const WIDEST = 5
const NARROWEST = 0.4

interface PixelSize { width: number; height: number }

// Pixel size of each media file loaded so far, by URL. The chat list mounts
// a message again whenever it scrolls back into view; a known size puts the
// tile at its final shape at once.
const knownSizes = new Map<string, PixelSize>()

/** A file's size: as loaded, or else as the server sent it with a picture.
 *  With either, the tile has its final shape before the file arrives. */
function sizeOf(attachment: Attachment): PixelSize | undefined {
  const loaded = knownSizes.get(attachment.url)
  if (loaded) return loaded
  if (attachment.width && attachment.height) return { width: attachment.width, height: attachment.height }
  return undefined
}

/** Pictures and videos go two to a row. An odd one out goes first, on a row
 *  of its own. */
function rowLengths(count: number): number[] {
  const pairs = Array<number>(Math.floor(count / 2)).fill(2)
  return count % 2 === 1 ? [1, ...pairs] : pairs
}

/** The inline style of each tile in one row. A tile's width is in proportion
 *  to its picture's shape, so the tiles of a row are equally tall and
 *  together fill the row at any width. A file of unknown size (a video,
 *  before it loads) gets a usual shape. */
function rowStyles(row: Attachment[]): CSSProperties[] {
  const sizes = row.map(sizeOf)
  let tallest = 0
  let allKnown = true
  for (const size of sizes) {
    if (size) tallest = Math.max(tallest, size.height)
    else allKnown = false
  }
  const maxHeight = Math.max(TILE_MIN, allKnown ? Math.min(ROW_MAX_HEIGHT, tallest * MAX_ENLARGE) : ROW_MAX_HEIGHT)
  const height = Math.min(ROW_HEIGHT, maxHeight)
  return row.map((attachment, index) => {
    const size = sizes[index]
    const shape = size ? size.width / size.height : isVideoType(attachment.type) ? 16 / 9 : 4 / 3
    const ratio = Math.min(WIDEST, Math.max(NARROWEST, shape))
    // The widths double as the shares of any spare room in the row: with
    // shares that add up to less than one, a row would not be filled.
    const width = height * ratio
    return { width, flexGrow: width, aspectRatio: String(ratio), maxHeight, minHeight: TILE_MIN }
  })
}

interface MediaTileProps {
  attachment: Attachment
  /** The tile's width and shape within its row. */
  style: CSSProperties
  /** The file has loaded and this is its size in pixels. */
  onSize: (width: number, height: number) => void
  onPreview?: (attachment: Attachment, playback?: PreviewPlayback) => void
  /** The browser cannot show this file: fall back to the plain file row. */
  onUnsupported: () => void
}

function ImageTile({ attachment, style, onSize, onPreview, onUnsupported }: MediaTileProps) {
  const { t } = useTranslation('components')
  const picture = (
    <img
      src={attachment.url}
      alt={attachment.name}
      className={styles.media}
      onLoad={e => onSize(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)}
      onError={onUnsupported}
    />
  )
  if (!onPreview) return <div className={styles.mediaTile} style={style}>{picture}</div>
  return (
    <button
      type="button"
      className={`${styles.mediaTile} ${styles.imageButton}`}
      style={style}
      onClick={() => onPreview(attachment)}
      title={t('attachment.clickToPreview')}
      aria-label={attachment.name}
    >
      {picture}
    </button>
  )
}

function VideoTile({ attachment, style, onSize, onPreview, onUnsupported }: MediaTileProps) {
  const { t } = useTranslation('components')
  const videoRef = useRef<HTMLVideoElement>(null)
  // Before the first play the tile is a thumbnail (the video's first frame
  // under a play button); from then on the browser's own controls run it.
  const [started, setStarted] = useState(false)
  const [duration, setDuration] = useState<number | null>(null)

  const play = () => {
    setStarted(true)
    void videoRef.current?.play().catch(() => {})
  }
  // The viewer takes over from where this player is.
  const expand = () => {
    const video = videoRef.current
    const playing = !!video && !video.paused && !video.ended
    video?.pause()
    onPreview?.(attachment, { startAt: video?.currentTime ?? 0, autoPlay: playing })
  }

  return (
    <div className={`${styles.mediaTile} ${styles.videoTile}`} style={style}>
      <video
        ref={videoRef}
        // The time fragment makes the browser show the first frame as the
        // thumbnail instead of an empty box.
        src={`${attachment.url}#t=0.001`}
        className={styles.media}
        preload="metadata"
        playsInline
        controls={started}
        // The expand button opens the viewer; the browser's own full screen
        // is offered there.
        controlsList="nofullscreen nodownload noremoteplayback"
        disablePictureInPicture
        onLoadedMetadata={e => {
          onSize(e.currentTarget.videoWidth, e.currentTarget.videoHeight)
          if (Number.isFinite(e.currentTarget.duration)) setDuration(e.currentTarget.duration)
        }}
        onError={onUnsupported}
      />
      {!started && (
        <button
          type="button"
          className={styles.playButton}
          onClick={play}
          title={t('attachment.playVideo')}
          aria-label={t('attachment.playVideo')}
        >
          <span className={styles.playGlyph}><Play size={20} fill="currentColor" /></span>
        </button>
      )}
      {!started && duration !== null && <span className={styles.duration}>{formatDuration(duration)}</span>}
      {onPreview && (
        <button
          type="button"
          className={styles.expandButton}
          onClick={expand}
          title={t('attachment.expandVideo')}
          aria-label={t('attachment.expandVideo')}
        >
          <Maximize2 size={14} />
        </button>
      )}
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────────

export function AttachmentDisplay({ attachments, onOpenFile, onOpenFolder, onPreview }: AttachmentDisplayProps) {
  const { t } = useTranslation(['components', 'common'])
  // Pictures and videos the browser could not show (by URL): they get the
  // plain file row, like any other attachment.
  const [unsupported, setUnsupported] = useState<ReadonlySet<string>>(() => new Set())
  // Counts the files loaded so far. A loaded file's size is now known, and
  // the rows are laid out again with it.
  const [, setLoaded] = useState(0)
  if (!attachments || attachments.length === 0) {
    return null
  }

  const isMedia = (attachment: Attachment) =>
    (isImageType(attachment.type) || isVideoType(attachment.type)) && !unsupported.has(attachment.url)

  const fileRow = (attachment: Attachment, index: number) => {
    const previewable = !!onPreview
    const body = (
      <>
        <div className={styles.thumbnailWrapper}>
          <div className={styles.fileIcon}>
            {getFileIcon(attachment.type)}
          </div>
        </div>

        <div className={styles.fileInfo}>
          <span className={styles.fileName} title={attachment.name}>
            {attachment.name}
          </span>
          <span className={styles.fileSize}>
            {formatFileSize(attachment.size)}
          </span>
        </div>
      </>
    )

    return (
      <div key={index} className={styles.attachment}>
        {previewable ? (
          <button
            type="button"
            className={styles.previewTrigger}
            onClick={() => onPreview!(attachment)}
            title={t('components:attachment.clickToPreview')}
          >
            {body}
          </button>
        ) : (
          body
        )}

        <div className={styles.actions}>
          {onOpenFile && (
            <IconButton
              icon={<ExternalLink size={14} />}
              size="sm"
              variant="ghost"
              tooltip={t('components:attachment.openFile')}
              onClick={() => onOpenFile(attachment.path)}
            />
          )}
          {onOpenFolder && (
            <IconButton
              icon={<FolderOpen size={14} />}
              size="sm"
              variant="ghost"
              tooltip={t('components:attachment.openFolder')}
              onClick={() => onOpenFolder(attachment.path)}
            />
          )}
        </div>
      </div>
    )
  }

  const mediaTile = (attachment: Attachment, index: number, style: CSSProperties) => {
    const Tile = isVideoType(attachment.type) ? VideoTile : ImageTile
    return (
      <Tile
        key={index}
        attachment={attachment}
        style={style}
        onSize={(width, height) => {
          if (width <= 0 || height <= 0) return
          knownSizes.set(attachment.url, { width, height })
          setLoaded(count => count + 1)
        }}
        onPreview={onPreview}
        onUnsupported={() => setUnsupported(prev => new Set(prev).add(attachment.url))}
      />
    )
  }

  // Attachments keep their order. Pictures and videos that follow one
  // another are laid out in rows; every other file keeps its own row.
  const blocks: React.ReactNode[] = []
  let run: [Attachment, number][] = []
  const endRun = () => {
    let next = 0
    for (const length of rowLengths(run.length)) {
      const row = run.slice(next, next + length)
      next += length
      const tileStyles = rowStyles(row.map(([attachment]) => attachment))
      blocks.push(
        <div key={`media-${row[0][1]}`} className={styles.mediaRow}>
          {row.map(([attachment, index], position) => mediaTile(attachment, index, tileStyles[position]))}
        </div>,
      )
    }
    run = []
  }
  attachments.forEach((attachment, index) => {
    if (isMedia(attachment)) {
      run.push([attachment, index])
    } else {
      endRun()
      blocks.push(fileRow(attachment, index))
    }
  })
  endRun()

  return <div className={styles.attachmentContainer}>{blocks}</div>
}
