import { useEffect, useState } from 'react'
import { words } from '../config/copy'
import { station } from '../lib/station'
import { ShellLoader } from './ShellLoader'

/** After this long the page says that something is wrong and offers a new start. */
const STUCK_MS = 9_000

/** The page while it starts, as index.html draws it before the code is there; its styles are there too. */
export function Splash() {
  const [stuck, setStuck] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => setStuck(true), STUCK_MS)
    return () => clearTimeout(t)
  }, [])
  const C = words().slow
  return (
    <div className="splash">
      <div className="loading-card">
        <ShellLoader size="surface" />
        <div className="loading-name">{station().name}</div>
        {stuck && (
          <div className="loading-stuck" role="status">
            <p><strong>{C.title}</strong><br />{C.hint}</p>
            <button type="button" className="ip-btn primary" onClick={() => location.reload()}>{C.reload}</button>
          </div>
        )}
      </div>
    </div>
  )
}
