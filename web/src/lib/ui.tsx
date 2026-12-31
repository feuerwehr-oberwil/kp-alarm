// Short messages and questions over the page: `toast()` and `await confirmDialog()`, from anywhere. One
// `<Overlays />` per page draws them.
import { useSyncExternalStore } from 'react'
import { Button } from '../components/Button'
import { words } from '../config/copy'
import { cx } from './cx'
import { Icon, type IconId } from './icons'
import { ConfirmCard, type ConfirmSpec } from './overlays/ConfirmCard'

/** A word in the message that a tap runs, like «Rückgängig». */
interface Action { label: string; run: () => void }
export type Tone = 'default' | 'success' | 'warn' | 'fail'
interface Toast { id: number; text: string; tone: Tone; action?: Action; leaving?: boolean }
interface Question extends ConfirmSpec { id: number; resolve: (yes: boolean) => void }

/** As long as `.toast.out` runs. */
const LEAVE_MS = 160
/** Time to read, to think and to tap. */
const ACTION_MS = 8_000
/** Longer texts stay longer. */
const readingTime = (text: string) => Math.min(10_000, Math.max(2_800, 1_800 + text.length * 45))
const ICON: Partial<Record<Tone, IconId>> = { success: 'check', warn: 'warn', fail: 'warn' }

let state: { toasts: readonly Toast[]; asked: Question | null; open: boolean } = { toasts: [], asked: null, open: false }
let next = 1
const listeners = new Set<() => void>()
const set = (patch: Partial<typeof state>) => { state = { ...state, ...patch }; listeners.forEach((l) => l()) }
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } }

/** What somebody has to know now and does not see where they look. */
export function toast(text: string, { tone = 'default', action }: { tone?: Tone; action?: Action } = {}): void {
  const id = next++
  // the same words again only start anew, but each action is its own
  set({ toasts: [...state.toasts.filter((t) => t.text !== text || t.action), { id, text, tone, action }].slice(-3) })
  setTimeout(() => dismissToast(id), action ? ACTION_MS : readingTime(text))
}
function dismissToast(id: number) {
  set({ toasts: state.toasts.map((t) => (t.id === id ? { ...t, leaving: true } : t)) })
  setTimeout(() => set({ toasts: state.toasts.filter((t) => t.id !== id) }), LEAVE_MS)
}

/** Something takes the whole screen: an open question is a no, and the short messages go. */
export function clearOverlays(): void {
  if (state.open) state.asked?.resolve(false)
  if (state.toasts.length) set({ toasts: [] })
}

/** true = the confirming button. A tap beside it, back and a second question are a no. */
export function confirmDialog(spec: Omit<ConfirmSpec, 'cancelLabel'>): Promise<boolean> {
  if (state.open) state.asked?.resolve(false)
  return new Promise((resolve) => {
    const id = next++
    // the card keeps its words while it closes
    const done = (yes: boolean) => { if (state.asked?.id === id) set({ open: false }); resolve(yes) }
    set({ asked: { ...spec, cancelLabel: words().cancel, id, resolve: done }, open: true })
  })
}

export function Overlays() {
  const { toasts, asked, open } = useSyncExternalStore(subscribe, () => state)
  return (
    <>
      <div className="toaster" aria-live="polite" role="status">
        {toasts.map((t) => {
          const icon = ICON[t.tone]
          return <div key={t.id} className={cx('toast', t.tone !== 'default' && t.tone, t.leaving && 'out')} onClick={() => dismissToast(t.id)}>
            {icon && <Icon id={icon} />}
            <span className="toast-text">{t.text}</span>
            {t.action && <Button variant="quiet" onClick={t.action.run}>{t.action.label}</Button>}
          </div>
        })}
      </div>
      {asked && <ConfirmCard key={asked.id} {...asked} open={open} onResolve={asked.resolve} />}
    </>
  )
}
