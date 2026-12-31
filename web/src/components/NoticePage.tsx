import { words } from '../config/copy'
import { Icon } from '../lib/icons'
import { Button } from './Button'

/** A whole page that says one thing that went wrong, and asks again. */
export function NoticePage({ title, hint, onRetry }: { title: string; hint: string; onRetry: () => void }) {
  return (
    <main className="cv-shell">
      <div className="cv-card cv-center">
        <div className="cv-notice" role="alert">
          <Icon id="warn" />
          <p>{title}</p>
          <p className="cv-hint">{hint}</p>
        </div>
        <Button onClick={onRetry}>{words().retry}</Button>
      </div>
    </main>
  )
}
