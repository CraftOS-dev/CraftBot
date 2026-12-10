import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Check, ChevronDown, Search } from 'lucide-react'
import { ProviderIcon } from './ProviderIcon'
import { useAnchoredMenu } from './useAnchoredMenu'
import styles from './ProviderSelect.module.css'
import menu from './DropdownMenu.module.css'

export interface ProviderOption {
  id: string
  name: string
}

interface ProviderSelectProps {
  value: string
  options: ProviderOption[]
  onChange: (id: string) => void
  ariaLabel?: string
}

// Lists longer than this get a filter box at the top of the menu.
const SEARCH_THRESHOLD = 8

/**
 * A provider picker: each provider shows its brand mark (ProviderIcon) in
 * the button and in the menu (placed by useAnchoredMenu).
 */
export function ProviderSelect({ value, options, onChange, ariaLabel }: ProviderSelectProps) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const listId = useId()

  const selected = options.find(o => o.id === value)
  const searchable = options.length > SEARCH_THRESHOLD
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return options
    return options.filter(o => o.name.toLowerCase().includes(q) || o.id.toLowerCase().includes(q))
  }, [options, query])

  const openMenu = () => {
    setQuery('')
    setActive(Math.max(0, options.findIndex(o => o.id === value)))
    setOpen(true)
  }

  const close = (refocus: boolean) => {
    setOpen(false)
    if (refocus) triggerRef.current?.focus()
  }

  const dismiss = useCallback(() => setOpen(false), [])
  const menuStyle = useAnchoredMenu(open, triggerRef, menuRef, dismiss)

  const choose = (id: string) => {
    if (id !== value) onChange(id)
    close(true)
  }

  // Focus the filter box (or the list) when the menu opens.
  useEffect(() => {
    if (!open) return
    ;(searchable ? searchRef.current : listRef.current)?.focus()
  }, [open, searchable])

  // Keep the highlighted row in view.
  useEffect(() => {
    if (!open) return
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${active}"]`)
      ?.scrollIntoView({ block: 'nearest' })
  }, [open, active])

  const onTriggerKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      openMenu()
    }
  }

  const onMenuKey = (e: KeyboardEvent<HTMLElement>) => {
    const last = filtered.length - 1
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault()
        setActive(i => (i >= last ? 0 : i + 1))
        break
      case 'ArrowUp':
        e.preventDefault()
        setActive(i => (i <= 0 ? last : i - 1))
        break
      case 'Home':
        e.preventDefault()
        setActive(0)
        break
      case 'End':
        e.preventDefault()
        setActive(last)
        break
      case 'Enter':
        e.preventDefault()
        if (filtered[active]) choose(filtered[active].id)
        break
      case 'Escape':
        e.preventDefault()
        e.stopPropagation()
        close(true)
        break
      case 'Tab':
        close(false)
        break
    }
  }

  const activeId = filtered[active] ? `${listId}-${filtered[active].id}` : undefined

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={`${styles.trigger} ${open ? styles.triggerOpen : ''}`}
        onClick={() => (open ? close(false) : openMenu())}
        onKeyDown={onTriggerKey}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={ariaLabel}
      >
        {selected ? (
          <>
            <ProviderIcon id={selected.id} size={18} />
            <span className={styles.triggerLabel}>{selected.name}</span>
          </>
        ) : (
          <span className={styles.triggerLabel}>{value}</span>
        )}
        <ChevronDown size={14} className={styles.chevron} />
      </button>

      {open &&
        createPortal(
          <div ref={menuRef} className={menu.menu} style={menuStyle}>
            {searchable && (
              <div className={menu.search}>
                <Search size={14} />
                <input
                  ref={searchRef}
                  value={query}
                  onChange={e => {
                    setQuery(e.target.value)
                    setActive(0)
                  }}
                  onKeyDown={onMenuKey}
                  placeholder={t('model.providerSearch')}
                  aria-controls={listId}
                  aria-activedescendant={activeId}
                  spellCheck={false}
                  autoComplete="off"
                />
              </div>
            )}
            <div
              ref={listRef}
              id={listId}
              role="listbox"
              aria-label={ariaLabel}
              aria-activedescendant={searchable ? undefined : activeId}
              tabIndex={-1}
              className={menu.list}
              onKeyDown={searchable ? undefined : onMenuKey}
            >
              {filtered.length === 0 ? (
                <div className={menu.empty}>{t('model.providerNoMatch')}</div>
              ) : (
                filtered.map((o, i) => {
                  const isSelected = o.id === value
                  return (
                    <div
                      key={o.id}
                      id={`${listId}-${o.id}`}
                      role="option"
                      aria-selected={isSelected}
                      data-index={i}
                      className={`${menu.option} ${i === active ? menu.optionActive : ''} ${isSelected ? menu.optionSelected : ''}`}
                      onMouseMove={() => i !== active && setActive(i)}
                      onClick={() => choose(o.id)}
                    >
                      <ProviderIcon id={o.id} size={18} />
                      <span className={menu.optionLabel}>{o.name}</span>
                      {isSelected && <Check size={14} className={menu.check} />}
                    </div>
                  )
                })
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  )
}
