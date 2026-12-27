import React, { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { BESIDE_MAX_SHARE, BESIDE_MIN_SHARE, BESIDE_MIN_WIDTH, maxBesideWidth, useNarrowScreen } from '../../features/agentApps/appSplit'
import { usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import styles from './AgentAppPage.module.css'

// Panel resize bounds (desktop = px width, mobile = height ratio): appSplit.ts.
// Dragging the panel narrower than the COLLAPSE threshold snaps it shut
// instead of clamping — a natural "drag it away to hide it" gesture.
const PANEL_COLLAPSE_WIDTH = BESIDE_MIN_WIDTH - 40
const MOBILE_COLLAPSE_RATIO = 0.07

/**
 * An app, or its build under way, with a panel beside it: the app's own panel
 * (AppPanel), or the chat of one of its sessions.
 */
export function AgentAppWorkspace({ panel, labels, reveal, rememberHidden = true, children }: {
  /** What the panel holds; it stays mounted while hidden (`visible` false). */
  panel: (visible: boolean) => React.ReactNode
  /** What the handle between the two does. */
  labels: { hide: string; show: string }
  /** Opens the panel each time it changes to a new value (the id of a
   *  question waiting there), even if the person had hidden it. */
  reveal?: string
  /** A hidden panel stays hidden, for every app. A session's chat is what was
   *  opened, so hiding it lasts only while it is open. */
  rememberHidden?: boolean
  children: (moving: boolean) => React.ReactNode
}) {
  // Panel layout: persisted preferences shared by every Agent App, so they
  // survive navigation, switching apps and reloads.
  const remembered = usePersistedState(UI_STATE.agentApp.chatPanelOpen)
  const visit = useState(true)
  const [showPanel, setShowPanel] = rememberHidden ? remembered : visit
  const [panelWidth, setPanelWidth] = usePersistedState(UI_STATE.agentApp.chatPanelWidth)
  const [mobileRatio, setMobileRatio] = usePersistedState(UI_STATE.agentApp.chatPanelMobileRatio)
  const isMobile = useNarrowScreen()
  const [isResizing, setIsResizing] = useState(false)
  const contentRef = useRef<HTMLDivElement>(null)
  // Tracks a pointer interaction on the seam handle so we can tell a click
  // (toggle the panel) from a drag (resize it).
  const dragRef = useRef<{ startX: number; startY: number; moved: boolean } | null>(null)

  // A saved width outside today's limits (wider than a smaller window
  // allows, or narrower than the minimum) shows within them, by the same
  // limits as dragging; the saved preference itself is left unchanged.
  const [contentWidth, setContentWidth] = useState(0)
  useEffect(() => {
    const el = contentRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setContentWidth(entry.contentRect.width))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  const shownPanelWidth = Math.max(
    BESIDE_MIN_WIDTH,
    contentWidth ? Math.min(panelWidth, maxBesideWidth(contentWidth)) : panelWidth,
  )

  // The seam handle does double duty: drag it to resize the panel, or click it
  // (no drag) to collapse/expand. Pointer events cover both mouse and touch.
  const handlePointerDown = (e: React.PointerEvent) => {
    e.preventDefault()
    dragRef.current = { startX: e.clientX, startY: e.clientY, moved: false }
    setIsResizing(true)
  }

  const togglePanel = () => setShowPanel(prev => !prev)

  // Once per value: collapsing the panel again afterwards is respected.
  useEffect(() => {
    if (reveal) setShowPanel(true)
  }, [reveal, setShowPanel])

  useEffect(() => {
    if (!isResizing) return

    // The drag ends and the panel collapses in one render: a pointermove is a
    // continuous event, so React would render the store's update (the panel
    // closing) before this component's (the drag ending), while the drag
    // still turns the panel's transition off, and the panel would jump shut.
    const collapseFromDrag = () => {
      dragRef.current = null
      flushSync(() => {
        setIsResizing(false)
        setShowPanel(false)
      })
    }

    const handlePointerMove = (e: PointerEvent) => {
      if (!dragRef.current) return
      if (
        Math.abs(e.clientX - dragRef.current.startX) > 4 ||
        Math.abs(e.clientY - dragRef.current.startY) > 4
      ) {
        dragRef.current.moved = true
      }
      // A collapsed panel has nothing to resize — the handle is click-only.
      if (!showPanel) return
      const rect = contentRef.current?.getBoundingClientRect()
      if (!rect) return
      if (isMobile) {
        const ratio = (rect.bottom - e.clientY) / rect.height
        // Dragged too small ⇒ collapse (animated) and end the drag.
        if (ratio < MOBILE_COLLAPSE_RATIO) {
          collapseFromDrag()
          return
        }
        setMobileRatio(Math.max(BESIDE_MIN_SHARE, Math.min(BESIDE_MAX_SHARE, ratio)))
      } else {
        const newWidth = rect.right - e.clientX
        if (newWidth < PANEL_COLLAPSE_WIDTH) {
          collapseFromDrag()
          return
        }
        setPanelWidth(Math.max(BESIDE_MIN_WIDTH, Math.min(maxBesideWidth(rect.width), newWidth)))
      }
    }

    const handlePointerUp = () => {
      // No meaningful movement ⇒ it was a click ⇒ toggle the panel.
      const wasClick = !!dragRef.current && !dragRef.current.moved
      dragRef.current = null
      setIsResizing(false)
      if (wasClick) togglePanel()
    }

    document.addEventListener('pointermove', handlePointerMove)
    document.addEventListener('pointerup', handlePointerUp)
    document.addEventListener('pointercancel', handlePointerUp)

    return () => {
      document.removeEventListener('pointermove', handlePointerMove)
      document.removeEventListener('pointerup', handlePointerUp)
      document.removeEventListener('pointercancel', handlePointerUp)
    }
  }, [isResizing, isMobile, showPanel])

  return (
    <div className={`${styles.container} ${isResizing ? styles.resizing : ''}`}>
      <div ref={contentRef} className={styles.content}>
        {/* Agent App Iframe */}
        <div className={styles.iframeContainer}>
          {children(isResizing)}
        </div>

        {/* Seam handle: drag to resize, click to collapse/expand. When
            collapsed the panel is gone and this parks at the edge as a
            half-visible tab — the only re-open affordance. */}
        <div
          className={`${styles.resizeHandle} ${!showPanel ? styles.resizeHandleCollapsed : ''} ${isResizing ? styles.resizing : ''}`}
          onPointerDown={handlePointerDown}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              togglePanel()
            }
          }}
          role="button"
          tabIndex={0}
          aria-expanded={showPanel}
          aria-label={showPanel ? labels.hide : labels.show}
          title={showPanel ? labels.hide : labels.show}
        >
          <span className={styles.resizeGrip} aria-hidden="true" />
        </div>

        {/* The panel. Kept mounted so collapse/expand can animate its
            width/height to zero and back. The inner wrapper holds its open
            size fixed, so its content slides out of view instead of reflowing
            as the outer size animates. Transitions are suppressed mid-drag
            (chatPanelDragging) so resizing tracks 1:1. */}
        <div
          className={`${styles.chatPanel} ${!showPanel ? styles.chatPanelCollapsed : ''} ${isResizing ? styles.chatPanelDragging : ''}`}
          style={
            isMobile
              ? { flexBasis: showPanel ? `${mobileRatio * 100}%` : '0%' }
              : { width: showPanel ? shownPanelWidth : 0 }
          }
          // Hidden, it is out of reach of the keyboard too.
          {...(showPanel ? {} : { 'aria-hidden': true, inert: '' })}
        >
          <div
            className={styles.chatPanelInner}
            style={isMobile ? undefined : { width: shownPanelWidth }}
          >
            {panel(showPanel)}
          </div>
        </div>
      </div>

      {/* Resize overlay — covers the Agent App iframe while dragging so the
          iframe doesn't swallow pointer events and abort the drag. */}
      {isResizing && <div className={styles.resizeOverlay} aria-hidden="true" />}

    </div>
  )
}
