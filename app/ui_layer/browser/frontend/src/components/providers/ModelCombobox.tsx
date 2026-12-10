import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown, Loader2 } from 'lucide-react'
import { useAnchoredMenu } from './useAnchoredMenu'
import styles from './ModelCombobox.module.css'
import menu from './DropdownMenu.module.css'

interface ModelComboboxProps {
  value: string
  onChange: (value: string) => void
  /** Model ids to offer, best first. */
  options: string[]
  placeholder?: string
  /** The provider's live list is still being fetched. */
  loading?: boolean
  ariaLabel?: string
}

/**
 * A model id field: free text, plus a dropdown of known model ids.
 *
 * Any id can be typed, so a model newer than the offered list still works.
 * Opening the list (chevron, click, ArrowDown) shows every option; typing
 * narrows it to the ids containing the text. Enter picks the highlighted
 * row only after the arrows moved to it, so a typed id is never replaced.
 */
export function ModelCombobox({ value, onChange, options, placeholder, loading, ariaLabel }: ModelComboboxProps) {
  const [open, setOpen] = useState(false)
  const [filtering, setFiltering] = useState(false)
  const [active, setActive] = useState(-1)
  const anchorRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const listId = useId()

  const shown = useMemo(() => {
    const q = filtering ? value.trim().toLowerCase() : ''
    return q ? options.filter(o => o.toLowerCase().includes(q)) : options
  }, [options, value, filtering])

  const menuOpen = open && shown.length > 0
  const dismiss = useCallback(() => setOpen(false), [])
  const menuStyle = useAnchoredMenu(menuOpen, anchorRef, menuRef, dismiss, 0)

  const showAll = () => {
    setFiltering(false)
    setActive(options.indexOf(value))
    setOpen(true)
  }

  const choose = (id: string) => {
    if (id !== value) onChange(id)
    setOpen(false)
    inputRef.current?.focus()
  }

  // Keep the highlighted row in view.
  useEffect(() => {
    if (!menuOpen || active < 0) return
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${active}"]`)
      ?.scrollIntoView({ block: 'nearest' })
  }, [menuOpen, active])

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    const last = shown.length - 1
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault()
        if (!menuOpen) showAll()
        else setActive(i => (i >= last ? 0 : i + 1))
        break
      case 'ArrowUp':
        e.preventDefault()
        if (!menuOpen) showAll()
        else setActive(i => (i <= 0 ? last : i - 1))
        break
      case 'Enter':
        if (menuOpen && shown[active]) {
          e.preventDefault()
          choose(shown[active])
        }
        break
      case 'Escape':
        if (menuOpen) {
          e.preventDefault()
          e.stopPropagation()
          setOpen(false)
        }
        break
      case 'Tab':
        setOpen(false)
        break
    }
  }

  const hasOptions = options.length > 0
  const activeId = menuOpen && shown[active] ? `${listId}-${active}` : undefined

  return (
    <div
      ref={anchorRef}
      className={`${styles.field} ${hasOptions ? styles.withToggle : ''} ${loading ? styles.withSpinner : ''}`}
    >
      <input
        ref={inputRef}
        type="text"
        className={styles.input}
        value={value}
        placeholder={placeholder}
        onChange={e => {
          onChange(e.target.value)
          setFiltering(true)
          setActive(-1)
          setOpen(true)
        }}
        onClick={() => !menuOpen && showAll()}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={activeId}
        spellCheck={false}
        autoComplete="off"
      />
      <span className={styles.adornments}>
        {loading && <Loader2 size={14} className={styles.spinner} />}
        {hasOptions && (
          <button
            type="button"
            className={styles.toggle}
            tabIndex={-1}
            aria-hidden="true"
            // Keep focus in the input, so its blur doesn't close the list
            // this click is about to open.
            onMouseDown={e => e.preventDefault()}
            onClick={() => {
              if (menuOpen) setOpen(false)
              else showAll()
              inputRef.current?.focus()
            }}
          >
            <ChevronDown size={14} className={menuOpen ? styles.chevronOpen : undefined} />
          </button>
        )}
      </span>

      {menuOpen &&
        createPortal(
          <div ref={menuRef} className={menu.menu} style={menuStyle}>
            <div ref={listRef} id={listId} role="listbox" aria-label={ariaLabel} className={menu.list}>
              {shown.map((o, i) => {
                const isSelected = o === value
                return (
                  <div
                    key={o}
                    id={`${listId}-${i}`}
                    role="option"
                    aria-selected={isSelected}
                    data-index={i}
                    className={`${menu.option} ${i === active ? menu.optionActive : ''} ${isSelected ? menu.optionSelected : ''}`}
                    onMouseDown={e => e.preventDefault()}
                    onMouseMove={() => i !== active && setActive(i)}
                    onClick={() => choose(o)}
                  >
                    <span className={menu.optionLabel}>{o}</span>
                    {isSelected && <Check size={14} className={menu.check} />}
                  </div>
                )
              })}
            </div>
          </div>,
          document.body,
        )}
    </div>
  )
}
