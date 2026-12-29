import type { InputHTMLAttributes, ReactNode } from 'react'
import { words } from '../config/copy'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'

/** Type to narrow the list below it. Esc empties it, then leaves it. */
export function SearchField({ value, onChange, count, className, ...rest }: {
  value: string
  onChange: (v: string) => void
  /** at the end, e.g. «2 von 42» */
  count?: ReactNode
  /** for the place, not the look */
  className?: string
} & Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'className'>) {
  return (
    <label className={cx('ui-search', className)}>
      <Icon id="search" />
      <input className="ui-search-input" value={value} onChange={(e) => onChange(e.target.value)} autoComplete="off" autoCorrect="off" autoCapitalize="none" spellCheck={false} enterKeyHint="search" {...rest}
        onKeyDown={(e) => {
          if (e.key !== 'Escape' || e.nativeEvent.isComposing) return
          if (value) { e.preventDefault(); e.stopPropagation(); onChange('') } else e.currentTarget.blur()
        }} />
      {count != null && <span className="ui-search-count" aria-live="polite">{count}</span>}
      {/* the press keeps the caret where it is */}
      {value && <button type="button" className="ui-search-x" aria-label={words().clearSearch} onMouseDown={(e) => e.preventDefault()} onClick={() => onChange('')}><Icon id="close" /></button>}
    </label>
  )
}
