import { useRef } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { usePopoverGuard } from './popoverGuard'
import { useBackLayer } from './layer'

export interface ConfirmSpec {
  title?: string
  /** the numbers, over the message */
  lead?: string
  message: string
  confirmLabel: string
  cancelLabel: string
  /** Red, and the focus stands on «Abbrechen». */
  danger?: boolean
}

/** The question of `confirmDialog()` (lib/ui). Every way out but the confirming button is a no. */
export function ConfirmCard({ open, title, lead, message, confirmLabel, cancelLabel, danger, onResolve }: ConfirmSpec & { open: boolean; onResolve: (yes: boolean) => void }) {
  const confirm = useRef<HTMLButtonElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  usePopoverGuard(open)
  useBackLayer(open, () => onResolve(false))
  return (
    <Dialog.Root open={open} onOpenChange={(next) => { if (!next) onResolve(false) }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="modal-backdrop confirm-backdrop" />
        <Dialog.Popup role="alertdialog" className="confirm-card ui-dialog" initialFocus={danger ? cancel : confirm} aria-label={title ?? message}>
          {title && <Dialog.Title className="confirm-title" render={<h3 />}>{title}</Dialog.Title>}
          <div className="confirm-body">{lead && <p className="confirm-msg"><strong>{lead}</strong></p>}<p className="confirm-msg">{message}</p></div>
          <div className="confirm-actions">
            <button ref={cancel} className="ip-btn" onClick={() => onResolve(false)}>{cancelLabel}</button>
            <button ref={confirm} className={`ip-btn ${danger ? 'ip-btn-danger' : 'primary'}`} onClick={() => onResolve(true)}>{confirmLabel}</button>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
