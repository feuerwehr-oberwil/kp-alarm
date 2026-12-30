import { useCallback, useEffect, useRef, useState } from 'react'
import { useCrew } from './context'

/** What `load` answers: asked when the component appears, on `reload`, and after each look of the store at the
 * station, answered or not. When the page comes back to the screen it asks at once, and the look that follows joins in.
 * An equal answer keeps its object; one that a newer answer overtook, or that comes after the component is gone, is
 * dropped. */
export function useFetched<T>(load: () => Promise<T>): { data: T | null; failed: boolean; reload: () => Promise<void> } {
  const { looks } = useCrew().state
  const [state, setState] = useState<{ data: T | null; failed: boolean }>({ data: null, failed: false })
  const latest = useRef(load)
  const asked = useRef(0)
  const answered = useRef(0)
  const gone = useRef(false)
  useEffect(() => { latest.current = load })
  const reload = useCallback(async () => {
    const turn = ++asked.current
    const next = await latest.current().then((data) => ({ data }), () => null)
    if (gone.current || turn < answered.current) return
    answered.current = turn
    setState((old) => (next ? { data: JSON.stringify(next.data) === JSON.stringify(old.data) ? old.data : next.data, failed: false } : { ...old, failed: true }))
  }, [])
  useEffect(() => {
    gone.current = false
    return () => { gone.current = true }
  }, [])
  /** asked because the page came back, and not answered yet */
  const back = useRef<Promise<void> | null>(null)
  useEffect(() => {
    const seen = () => { if (document.visibilityState === 'visible') back.current ??= reload().finally(() => { back.current = null }) }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [reload])
  useEffect(() => { if (!back.current) void reload() }, [reload, looks])
  return { ...state, reload }
}
