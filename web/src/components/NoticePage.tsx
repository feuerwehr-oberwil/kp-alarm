import { words } from '../config/copy'
import { Icon } from '../lib/icons'
import { ActionButton } from './ActionButton'

/** A whole page that says one thing that went wrong, and asks again. */
export function NoticePage({ title, hint, onRetry }: { title: string; hint: string; onRetry: () => unknown }) {
  return (
    <main className="cv-shell">
      <div className="cv-card cv-center">
        <div className="cv-notice" role="alert">
          <Icon id="warn" />
          <p>{title}</p>
          <p className="cv-hint">{hint}</p>
        </div>
        <ActionButton run={onRetry}>{words().retry}</ActionButton>
      </div>
    </main>
  )
}
