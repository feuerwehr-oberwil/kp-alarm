// A part of the page in a file of its own: what stands there while it loads, and where it does not come – no network in
// that second, or a file of a build that an update replaced. ⚠️ Without this React takes the whole page away, also a
// running alarm.
import { Component, lazy, Suspense, type ComponentType, type ReactNode } from 'react'
import { words } from '../config/copy'
import { NoticePage } from './NoticePage'

class PartMissing extends Error {
  constructor(cause: unknown, /** the next one that shows the part asks for its file again */ readonly renew: () => void) { super('a part of the page did not load', { cause }) }
}

/** `lazy`, but a part that did not load is asked for again the next time it is shown.
 *  ⚠️ Safari keeps a missing file that the part itself needs as missing until the page loads anew, so where the part is
 *  what the person asked for, `failed` offers that. Only inside `Safely`. */
export function later<P extends object>(load: () => Promise<ComponentType<P>>): ComponentType<P> {
  const ask = () => lazy(() => load().then((part) => ({ default: part }), (e: unknown) => { throw new PartMissing(e, () => { Part = ask() }) }))
  let Part = ask()
  return function Later(props: P) { return <Part {...props} /> }
}

class Caught extends Component<{ failed: ReactNode; children: ReactNode }, { broken: boolean }> {
  override state = { broken: false }
  static getDerivedStateFromError = () => ({ broken: true })
  // ⚠️ not before React gave the part up: it tries a broken one once more, and without a network that would never end
  override componentDidCatch(e: unknown) { if (e instanceof PartMissing) e.renew() }
  override render() { return this.state.broken ? this.props.failed : this.props.children }
}

/** The page's own words for a part, or a page, that cannot be shown. */
export function ReloadPage() {
  const C = words()
  return <NoticePage title={C.broken} hint={C.slow.hint} onRetry={() => location.reload()} />
}

/** Goes around a part, and once around each page. */
export const Safely = ({ loading = null, failed = <ReloadPage />, children }: { loading?: ReactNode; failed?: ReactNode; children: ReactNode }) => (
  <Caught failed={failed}><Suspense fallback={loading}>{children}</Suspense></Caught>
)
