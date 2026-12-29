// 24h wheel picker — the app's own time/date entry: native pickers render AM/PM on English-language devices
// and can't be themed, so this popover gives the iOS-style scroll wheels with a GUARANTEED 24h clock on every
// device.

import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { words } from '../config/copy'
import { fmtWheelDay, hhmm, pad2 } from '../lib/format'
import { scrollBehavior } from '../lib/reducedMotion'
import { autoColon, parseTypedTime } from '../lib/typedTime'
import w from './WheelPicker.module.css'
import { Button } from './Button'
import { usePopoverGuard } from '../lib/overlays/popoverGuard'
import { useRowNeed } from '../lib/useRowNeed'
import { useBackLayer } from '../lib/overlays/layer'

const ITEM_H = 44 // px, one row: the same as in styles/parts.css

/** A clock has no first and no last minute: these columns hold their list several times and keep the finger in
 *  the middle copy. Seven is further than a hard fling carries. */
const LOOPS = 7
const MID_BAND = 3

function Wheel({ items, index, onIndex, ariaLabel, loop = false, day = false, onTapSelected }: {
  items: string[]
  index: number
  onIndex: (i: number) => void
  ariaLabel: string
  /** a tap on the row ALREADY under the band – the hour/minute wheels type the time then */
  onTapSelected?: () => void
  /** wrap around — for the values that genuinely have no ends (hour, minute). A bounded list must NOT loop:
   * running off the end of those means the value does not exist, and a wheel that silently returns to January
   * says it does. */
  loop?: boolean
  /** the day column: wider than hour/minute and never wrapping (see fmtWheelDay) */
  day?: boolean
}) {
  const ref = useRef<HTMLDivElement>(null)
  const settle = useRef(0)
  const n = items.length
  // the same list, several times over — identical content, so a jump between copies is invisible
  const rows = loop ? Array.from({ length: n * LOOPS }, (_, i) => items[i % n]) : items
  const base = loop ? MID_BAND * n : 0
  const top = (i: number) => (base + i) * ITEM_H

  // position on mount / external change (e.g. «Jetzt») without fighting the user's scroll
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const at = Math.round(el.scrollTop / ITEM_H)
    if (!loop) { if (at !== index) el.scrollTop = index * ITEM_H; return }
    // already showing this value in SOME band → leave it alone, or every settle would yank the
    // column back to the middle under the finger
    if (((at % n) + n) % n !== index) el.scrollTop = top(index)
  }, [index, loop, n]) // eslint-disable-line react-hooks/exhaustive-deps -- `top` is derived from these

  const onScroll = () => {
    window.clearTimeout(settle.current)
    settle.current = window.setTimeout(() => {
      const el = ref.current
      if (!el) return
      const at = Math.round(el.scrollTop / ITEM_H)
      const i = loop ? ((at % n) + n) % n : Math.max(0, Math.min(n - 1, at))
      const target = loop ? top(i) : i * ITEM_H
      // the strip snaps loosely, so a fling sails through; this lands it on a row. The hop between two
      // copies is not animated: it would run backwards through the whole list.
      if (loop && (at < n || at >= (LOOPS - 1) * n)) el.scrollTop = target
      else if (Math.round(el.scrollTop) !== target) el.scrollTo({ top: target, behavior: scrollBehavior() })
      if (i !== index) onIndex(i)
    }, 90)
  }
  return (
    <div className={`wheel${day ? ' wheel-day' : ''}`} data-scroll-physics ref={ref} onScroll={onScroll} role="listbox" aria-label={ariaLabel} tabIndex={0}>
      <div className="wheel-pad" aria-hidden />
      {rows.map((it, i) => {
        const value = loop ? i % n : i
        // the row in the middle copy, not all seven
        const on = value === index && (!loop || Math.floor(i / n) === MID_BAND)
        return (
          <button
            key={i} type="button" role="option" aria-selected={on}
            className={`wheel-item${on ? ' on' : ''}`}
            onClick={() => {
              if (on && onTapSelected) { onTapSelected(); return }
              onIndex(value); const el = ref.current; if (el) el.scrollTo({ top: i * ITEM_H, behavior: scrollBehavior() })
            }}
          >{it}</button>
        )
      })}
      <div className="wheel-pad" aria-hidden />
    </div>
  )
}

const HOURS = Array.from({ length: 24 }, (_, i) => pad2(i))
const MINUTES = Array.from({ length: 60 }, (_, i) => pad2(i))

export interface WheelValue { y: number; mo: number; d: number; h: number; mi: number }

const inViewport = (at: number, size: number, room: number) => Math.max(8, Math.min(at, room - size - 8))

/** Day, hour and minute under the field that opened it: wheels for a finger, a text field for a keyboard. A tap
 *  on the time under the band turns the wheels into the field. */
export function WheelPopover({ anchor, initial, days, onCommit, onNow, onClear, onClose, returnFocus, note }: {
  anchor: DOMRect
  initial: Date
  days: Date[]
  onCommit: (v: WheelValue) => void
  /** «Jetzt» as an instant: in the hour that autumn has twice the wheels cannot say which one is now */
  onNow: () => void
  /** absent = nothing to clear */
  onClear?: () => void
  onClose: () => void
  /** Esc gives the focus back to it */
  returnFocus: RefObject<HTMLElement | null>
  /** why this value cannot be chosen, null = it can */
  note: (v: WheelValue) => string | null
}) {
  usePopoverGuard(true)
  useBackLayer(true, onClose)
  const errorId = useId()
  const [invalid, setInvalid] = useState(false)
  const C = words().wheel
  const [coarse] = useState(() => window.matchMedia('(pointer: coarse)').matches)
  const [typing, setTyping] = useState(!coarse)
  const [v, setV] = useState<WheelValue>({ y: initial.getFullYear(), mo: initial.getMonth() + 1, d: initial.getDate(), h: initial.getHours(), mi: initial.getMinutes() })
  const [typed, setTyped] = useState(() => hhmm(initial))
  const dayList = useMemo(() => {
    const midnights = days.map((d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime())
    return [...new Set(midnights)].sort((a, b) => a - b).map((t) => new Date(t))
  }, [days])
  const dayIndex = Math.max(0, dayList.findIndex((d) => d.getFullYear() === v.y && d.getMonth() + 1 === v.mo && d.getDate() === v.d))
  const setDay = (i: number) => {
    const d = dayList[i]
    if (d) setV((p) => ({ ...p, y: d.getFullYear(), mo: d.getMonth() + 1, d: d.getDate() }))
  }

  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // a tap beside it only closes it: the click that follows must not press what lies underneath
    const onDown = (e: PointerEvent) => {
      if (!ref.current || ref.current.contains(e.target as Node)) return
      e.preventDefault()
      e.stopPropagation()
      const swallow = (click: Event) => { click.stopPropagation(); click.preventDefault() }
      document.addEventListener('click', swallow, { capture: true, once: true })
      window.setTimeout(() => document.removeEventListener('click', swallow, { capture: true }), 400)
      onClose()
    }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose(); returnFocus.current?.focus() } }
    document.addEventListener('pointerdown', onDown, true)
    window.addEventListener('keydown', onKey, true)
    return () => { document.removeEventListener('pointerdown', onDown, true); window.removeEventListener('keydown', onKey, true) }
  }, [onClose, returnFocus])

  // as wide as its buttons need in this language
  const actions = useRef<HTMLDivElement>(null)
  const actionsWidth = useRowNeed(actions, ref)

  const said = note(v)
  const commit = () => {
    const time = typing ? parseTypedTime(typed) : [v.h, v.mi]
    if (!time) return setInvalid(true)
    const out = { ...v, h: time[0], mi: time[1] }
    if (!note(out)) onCommit(out)
  }
  const startTyping = () => { setTyped(`${pad2(v.h)}:${pad2(v.mi)}`); setInvalid(false); setTyping(true) }

  // the wheels stand below the field, the keyboard's field above it, and always inside the screen
  const height = 18 + (typing ? 52 : 220) + 48 + 30 + (invalid ? 56 : 0)
  const width = Math.min(window.innerWidth - 16, Math.max(300, actionsWidth))
  const roomBelow = window.innerHeight - anchor.bottom >= height + 16
  const above = typing ? anchor.top >= height + 16 || !roomBelow : !roomBelow
  const style: CSSProperties = {
    position: 'fixed', width, left: inViewport(anchor.left, width, window.innerWidth),
    top: inViewport(above ? anchor.top - 6 - height : anchor.bottom + 6, height, window.innerHeight),
  }

  return createPortal(
    <div className="wheelpop" style={style} ref={ref} role="dialog">
      <div className="wheelpop-cols">
        {!typing ? (
          <>
            <Wheel day ariaLabel={C.day} items={dayList.map(fmtWheelDay)} index={dayIndex} onIndex={setDay} />
            <Wheel loop ariaLabel={C.hour} items={HOURS} index={v.h} onIndex={(i) => setV((p) => ({ ...p, h: i }))} onTapSelected={startTyping} />
            <Wheel loop ariaLabel={C.minute} items={MINUTES} index={v.mi} onIndex={(i) => setV((p) => ({ ...p, mi: i }))} onTapSelected={startTyping} />
            <div className="wheelpop-band" aria-hidden />
          </>
        ) : (
          <div className={w.typedRow}>
            <select className={w.daySel} aria-label={C.day} value={dayIndex} onChange={(e) => setDay(Number(e.target.value))}>
              {dayList.map((d, i) => <option key={d.getTime()} value={i}>{fmtWheelDay(d)}</option>)}
            </select>
            <span className={w.dash} aria-hidden>–</span>
            {/* the phone's digit pad has no colon: autoColon puts it in */}
            <input className={w.typed} value={typed} inputMode="numeric" enterKeyHint="done" autoFocus autoComplete="off" autoCorrect="off" spellCheck={false}
              onFocus={coarse ? (e) => e.currentTarget.select() : undefined}
              aria-label={`${C.hour} / ${C.minute}`} placeholder="--:--" aria-invalid={invalid || undefined} aria-describedby={invalid ? errorId : undefined}
              onChange={(e) => {
                const shown = autoColon(typed, e.target.value)
                setTyped(shown)
                setInvalid(false)
                const time = parseTypedTime(shown)
                if (time) setV((p) => ({ ...p, h: time[0], mi: time[1] }))
              }}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); commit() } }} />
          </div>
        )}
      </div>
      {said && <p className={`${w.note} ${w.noteBad}`} aria-live="polite">{said}</p>}
      {invalid && <p id={errorId} className={w.error} role="alert">{C.invalidTime}</p>}
      <div className="wheelpop-actions" ref={actions}>
        {onClear && <Button onClick={onClear}>{words().clear}</Button>}
        <Button onClick={onNow}>{C.now}</Button>
        <Button variant="primary" disabled={!!said} onClick={commit}>{C.ok}</Button>
      </div>
    </div>,
    document.body,
  )
}
