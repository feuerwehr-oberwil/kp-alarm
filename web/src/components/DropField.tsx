// Fields that unfold their choices right below them. The list pushes the rest of the form down and covers nothing, so it
// needs no place of its own on a phone and every choice keeps its full width.
import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from 'react'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'
import s from './DropField.module.css'

interface Fold {
  label: string
  open: boolean
  onOpen: (open: boolean) => void
}

/** Esc closes the list first, and only then the sheet around it. */
const escape = ({ open, onOpen }: Fold) => (e: KeyboardEvent) => {
  if (e.key !== 'Escape' || !open || e.defaultPrevented) return
  e.preventDefault()
  e.stopPropagation()
  onOpen(false)
}

/** For the button that opens the list. A choice or Esc takes the list away with the focus in it: it goes back to the button. */
function useFocusBack(open: boolean) {
  const button = useRef<HTMLButtonElement>(null)
  const was = useRef(open)
  useEffect(() => {
    if (was.current && !open && document.activeElement === document.body) button.current?.focus()
    was.current = open
  }, [open])
  return button
}

function List({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  // a field at the foot of the form: what it opens comes into view
  useEffect(() => { if (box.current && 'scrollIntoView' in box.current) box.current.scrollIntoView({ block: 'nearest' }) }, [])
  return <div ref={box} id={id} role="group" aria-label={label} className={s.list}>{children}</div>
}

/** Shows what is chosen; a tap unfolds `children`, mostly `DropRow`s. */
export function DropField({ value, hint, children, ...fold }: Fold & {
  value: string
  /** stands there while nothing is chosen */
  hint?: string
  children: ReactNode
}) {
  const id = useId()
  const { label, open, onOpen } = fold
  const button = useFocusBack(open)
  return (
    <div className="ip-field" onKeyDown={escape(fold)}>
      <span id={`${id}l`}>{label}</span>
      <button ref={button} type="button" id={`${id}v`} className={cx(s.field, open && s.open)} aria-labelledby={`${id}l ${id}v`} aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => onOpen(!open)}>
        <span className={cx(!value && s.hint)}>{value || hint}</span><Icon id="chevron" />
      </button>
      {open && <List id={id} label={label}>{children}</List>}
    </div>
  )
}

/** One line to write in, with words to take instead of writing. */
export function WriteOrPick({ value, onChange, maxLength, hint, pick, options, ...fold }: Fold & {
  value: string
  onChange: (value: string) => void
  maxLength: number
  hint: string
  /** names the list and the button that opens it */
  pick: string
  options: readonly string[]
}) {
  const id = useId()
  const { label, open, onOpen } = fold
  const button = useFocusBack(open)
  return (
    <div className="ip-field" onKeyDown={escape(fold)}>
      <label className={s.label} htmlFor={`${id}i`}>{label}</label>
      <div className={s.write}>
        <input id={`${id}i`} value={value} maxLength={maxLength} placeholder={hint} onChange={(e) => onChange(e.target.value)} />
        <button ref={button} type="button" className={cx(open && s.open)} aria-label={pick} aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => onOpen(!open)}><Icon id="chevron" /></button>
      </div>
      {open && <List id={id} label={pick}>{options.map((o) => <DropRow key={o} one on={o === value} onClick={() => { onChange(o); onOpen(false) }}>{o}</DropRow>)}</List>}
    </div>
  )
}

/** A choice in the list: a tick box, or with `one` a ✓ at the end of the single one that counts. */
export function DropRow({ on, one = false, end, onClick, children }: { on: boolean; one?: boolean; end?: string | number; onClick: () => void; children: string }) {
  return (
    <button type="button" className={cx(s.row, !one && on && s.on)} aria-pressed={on} aria-label={end == null ? undefined : `${children} · ${end}`} onClick={onClick}>
      {!one && <span className={s.box}>{on && <Icon id="check" />}</span>}
      <span>{children}</span>
      {end != null && <small>{end}</small>}
      {one && on && <Icon id="check" />}
    </button>
  )
}
