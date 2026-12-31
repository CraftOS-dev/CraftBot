import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppWindow, Check, MessageSquare, Search } from 'lucide-react'
import { referenceKey, searchReferences, type ReferenceCandidate } from './references'
import type { ReferenceInput } from '../../types'
import { useSubmenuPlacement } from '../../hooks'
import styles from './References.module.css'

const SIZE = { width: 260, height: 400 }

interface Props {
  open: boolean
  items: ReferenceCandidate[]
  selected: ReferenceInput[]
  onSelect: (item: ReferenceCandidate) => boolean
  onRemove: (item: ReferenceInput) => void
  onClose: () => void
}

/** Nested + menu context picker; selections stay visible in the chat draft. */
export function ReferencePicker({ open, items, selected, onSelect, onRemove, onClose }: Props) {
  const { t } = useTranslation(['chat', 'common'])
  const [query, setQuery] = useState('')
  const root = useRef<HTMLDivElement>(null)
  const placement = useSubmenuPlacement(open, root, SIZE)
  const search = useRef<HTMLInputElement>(null)
  const close = useRef(onClose)
  close.current = onClose
  const results = useMemo(() => searchReferences(items, query).sort((a, b) => Number(a.kind === 'agent_app') - Number(b.kind === 'agent_app')), [items, query])
  const selectedKeys = new Set(selected.map(referenceKey))

  useEffect(() => {
    if (!open) return
    setQuery('')
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.parentElement?.contains(event.target)) close.current()
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])

  const toggle = (item: ReferenceCandidate) => {
    if (selectedKeys.has(referenceKey(item))) onRemove(item)
    else if (!onSelect(item)) return
    onClose()
  }
  if (!open) return null

  return <div ref={root} role="dialog" aria-label={t('chat:references.pickerTitle')}
    className={styles.pickerPopover} style={placement}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose() }
    }}>
    <div className={styles.searchField}>
      <Search size={15} aria-hidden="true" />
      <input data-context-search ref={search} aria-label={t('chat:references.search')} placeholder={t('chat:references.search')} value={query}
        onChange={event => setQuery(event.target.value)}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing) return
          if (event.key === 'ArrowDown') { event.preventDefault(); root.current?.querySelector<HTMLButtonElement>('[data-reference-row]:not(:disabled)')?.focus() }
          if (event.key === 'Enter' && results[0]) { event.preventDefault(); toggle(results[0]) }
        }} />
    </div>
    <div className={styles.pickerResults}>
      {results.map((item, index) => {
        const isSelected = selectedKeys.has(referenceKey(item))
        const Icon = item.kind === 'session' ? MessageSquare : AppWindow
        return <div key={referenceKey(item)}>
          {(index === 0 || results[index - 1].kind !== item.kind) && <div className={styles.groupLabel}>{t(`chat:references.${item.kind}`)}</div>}
          <button type="button" data-reference-row title={item.label} className={styles.sourceRow}
          aria-pressed={isSelected} disabled={!isSelected && selected.length >= 8} onClick={() => toggle(item)}
          onKeyDown={event => {
            if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
            event.preventDefault()
            const rows = Array.from(root.current?.querySelectorAll<HTMLButtonElement>('[data-reference-row]:not(:disabled)') || [])
            const index = rows.indexOf(event.currentTarget)
            rows[(index + (event.key === 'ArrowDown' ? 1 : rows.length - 1)) % rows.length]?.focus()
          }}>
          <span className={styles.sourceIcon}><Icon size={14} aria-hidden="true" /></span>
          <span className={styles.sourceText}>
            <span className={styles.sourceTitle}>{item.label}</span>
          </span>
          <span className={styles.selectionMark}>{isSelected && <Check size={12} aria-hidden="true" />}</span>
        </button></div>
      })}
      {!results.length && <div className={styles.empty} role="status"><Search size={22} aria-hidden="true" /><span>{t('chat:references.noMatches')}</span><small>{t('chat:references.emptyHint')}</small></div>}
    </div>
  </div>
}
