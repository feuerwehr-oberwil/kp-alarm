import { createContext, use, useEffect, useRef, type ReactNode, type RefObject } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Icon } from '../icons'
import { words } from '../../config/copy'
import { keyboardLift, useKeyboardInset } from '../useKeyboardInset'
import { useDismissGrace } from './dismissGrace'
import { SheetGrab } from './SheetGrab'
import { useMobileScrollLock } from './useMobileScrollLock'
import { SheetFoot } from './SheetFoot'
import { leaveBottomSheet, useSwipeDismiss } from './swipeDismiss'
import { popoverOpen } from './popoverGuard'
import { useFieldFirst } from './fieldFirst'
import { useBackLayer } from './layer'

/** The shared modal Sheet — ONE overlay primitive behind every `.ip-sheet`. Base UI portals the Backdrop and
 * Popup as siblings, so the scrim is `.ui-backdrop` and the centering is `.ip-sheet.ui-dialog`. */
export interface SheetProps {
  open: boolean
  onClose: () => void
  /** Standard header title. Omit + pass `ariaLabel` for a sheet with a custom/no visible header. */
  title?: ReactNode
  /** Accessible name when `title` is absent or decorative. */
  ariaLabel?: string
  children: ReactNode
  /** Right-aligned action row (`.ip-actions`). */
  footer?: ReactNode
  /** `.ip-wide` frame. */
  wide?: boolean
  /** `.ip-fit` — hug content instead of the fixed 800px frame. */
  fit?: boolean
  /** Extra class(es) on the popup, e.g. `ap-sheet`, `report-preflight`. */
  sheetClassName?: string
  /**
   * Swipe the phone bottom sheet down to close it (`swipeDismiss`). ON by default — it is what a
   * bottom sheet's shape promises, so it belongs to the primitive and not to a call site. Pass
   * `false` only for a surface that owns the vertical gesture itself.
   */
  swipeToClose?: boolean
  /** Override where focus lands on open (default: Base UI picks the first focusable). */
  initialFocus?: RefObject<HTMLElement | null>
  /**
   * Whether focus goes back to where it came from on close (default: yes). A function is asked at
   * the moment of closing – return `false` for a close that hands over to a field outside the
   * sheet, whose own focus the return would otherwise take away (Journal · «Text bearbeiten»).
   */
  finalFocus?: boolean | (() => boolean)
  /** Modality. Scroll-lock is dropped with it, but the kiosk `body { overflow: hidden }` already prevents
   * background scroll, so that's redundant. Pass `modal` (true) only for a sheet with NO body-portalled child
   * popup. */
  modal?: boolean | 'trap-focus'
}

/** true around a screen that waits under another one: its sheets close with it, and come back as they were. */
export const Covered = createContext(false)

export function Sheet({ open: wanted, onClose, title, ariaLabel, children, footer, wide, fit, sheetClassName, swipeToClose = true, initialFocus, finalFocus, modal = 'trap-focus' }: SheetProps) {
  const covered = use(Covered)
  const open = wanted && !covered
  const kbInset = useKeyboardInset(open)
  const cls = ['ip-sheet', 'ui-dialog', wide && 'ip-wide', fit && 'ip-fit', sheetClassName, kbInset > 0 && 'is-kb'].filter(Boolean).join(' ')
  useMobileScrollLock(open)
  const isOpeningEcho = useDismissGrace(open)
  const popupRef = useRef<HTMLDivElement>(null)
  const backdropRef = useRef<HTMLDivElement>(null)
  // the keys take the lower half of the sheet: the field somebody writes in stays in sight, with its label
  useEffect(() => {
    const field = document.activeElement
    if (kbInset > 0 && field && popupRef.current?.contains(field)) (field.closest('label') ?? field).scrollIntoView({ block: 'nearest' })
  }, [kbInset])
  // every close leaves the way a phone bottom sheet came in — down (swipeDismiss · leaveBottomSheet)
  const close = () => leaveBottomSheet(popupRef.current, backdropRef.current, onClose)
  // phone bottom sheet: push it back down and it goes away (see swipeDismiss)
  const swipe = useSwipeDismiss({ onClose, enabled: swipeToClose, backdrop: backdropRef })
  // the keyboard goes first: with a field focused, the first ✕ / outside tap only blurs it (fieldFirst)
  const { keyboardFirst, ...kbFirst } = useFieldFirst(open)
  // the native back (Android's back, the iOS edge swipe) closes it – one layer per press (overlays/layer)
  useBackLayer(open, close)
  return (
    <Dialog.Root
      open={open}
      modal={modal}
      onOpenChange={(next, details) => {
        if (next) return
        // a touch surface opened from pointerup gets its own synthetic mousedown back as an
        // "outside press" — ignore it (see dismissGrace)
        if (isOpeningEcho(details.reason)) { details.cancel(); return }
        if ((details.reason === 'outside-press' || details.reason === 'escape-key') && popoverOpen()) {
          details.cancel(); return
        }
        if (keyboardFirst(details.reason)) { details.cancel(); return }
        close()
      }}
    >
      <Dialog.Portal keepMounted={wanted}>
        <Dialog.Backdrop ref={backdropRef} className="ui-backdrop" />
        <Dialog.Popup ref={popupRef} {...kbFirst} className={cls} style={keyboardLift(kbInset)} initialFocus={initialFocus} finalFocus={finalFocus} aria-label={title == null ? ariaLabel : undefined} {...swipe}>
          {swipeToClose && <SheetGrab />}
          <div className="ip-head">
            {title != null && <Dialog.Title>{title}</Dialog.Title>}
            <Dialog.Close className="ip-x" aria-label={words().close}><Icon id="close" /></Dialog.Close>
          </div>
          <div className="ip-body">{children}</div>
          {footer && <SheetFoot className="ip-actions">{footer}</SheetFoot>}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
