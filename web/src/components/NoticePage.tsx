import type { ReactNode } from 'react'
import { words } from '../config/copy'
import { Icon } from '../lib/icons'
import { Button } from './Button'

/** A whole page that says one thing. `onRetry` only where asking again can change the answer. */
export function NoticePage({ warn = true, title, hint, role = 'alert', onRetry, children }: {
  warn?: boolean
  title: string
  hint?: string | (string | false | null)[]
  role?: 'alert' | 'status'
  onRetry?: () => void
  children?: ReactNode
}) {
  return (
    <main className="cv-shell">
      <div className="cv-card cv-center">
        <div className="cv-notice" role={role}>
          {warn && <Icon id="warn" />}
          <p>{title}</p>
          {[hint].flat().map((line) => line && <p key={line} className="cv-hint">{line}</p>)}
        </div>
        {children}
        {onRetry && <Button onClick={onRetry}>{words().retry}</Button>}
      </div>
    </main>
  )
}
