import { useRef, useState } from 'react'
import { words } from '../config/copy'
import { dayRange, FIELD_WHEN_EMPTY, fieldDay, hhmm, wallInstant } from '../lib/format'
import { serverNow } from '../lib/serverClock'
import { WheelPopover } from './WheelPicker'

/** Day and time, always 24 hours, in and out as ISO. A tap opens the wheels. An «OK» on the minute the value
 *  already names says nothing, so a kept value keeps its seconds. */
export function DateTimeField({ value, onCommit, disabled, ariaLabel, days, opensOn }: {
  /** '' or absent = nothing chosen */
  value?: string
  onCommit: (iso: string | null) => void
  disabled?: boolean
  ariaLabel: string
  /** the days to choose from; default: the next seven */
  days?: Date[]
  /** where an empty field's wheels stand first (ISO), default: now */
  opensOn?: string
}) {
  const [anchor, setAnchor] = useState<DOMRect | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const [now] = useState(serverNow)
  const at = [value, opensOn].map((iso) => new Date(iso ?? NaN)).find((d) => !Number.isNaN(d.getTime())) ?? new Date(now)
  const offered = days ?? dayRange(new Date(now), new Date(now + 6 * 86_400_000))
  const set = (iso: string | null) => { setAnchor(null); onCommit(iso) }
  return (
    <span className="timefield">
      <button type="button" ref={button} className={`timefield-trigger dt${value ? '' : ' empty'}`} disabled={disabled} aria-label={ariaLabel} onClick={(e) => setAnchor(e.currentTarget.getBoundingClientRect())}>
        {value ? <><span className="timefield-day">{fieldDay(at, new Date(now).getFullYear())}</span> <span className="timefield-clock">{hhmm(at)}</span></> : FIELD_WHEN_EMPTY}
      </button>
      {anchor && (
        <WheelPopover anchor={anchor} initial={at} days={[...offered, at]} onClose={() => setAnchor(null)} returnFocus={button}
          note={(v) => (wallInstant(v) ? null : words().wheel.skippedTime)}
          onCommit={(v) => {
            const chosen = wallInstant(v, at)
            if (!chosen) return
            if (value && chosen.getTime() === Math.floor(at.getTime() / 60_000) * 60_000) setAnchor(null)
            else set(chosen.toISOString())
          }}
          onNow={() => set(new Date(serverNow()).toISOString())}
          onClear={value ? () => set(null) : undefined} />
      )}
    </span>
  )
}
