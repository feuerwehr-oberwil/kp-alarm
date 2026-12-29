import { useCallback, useEffect, useRef } from 'react'

/** Cadence of the always-on watches. Slow on purpose: they backstop a push that already
 *  happened (alarm auto-open, a colleague's take), they don't carry it. */
export const WATCH_POLL_MS = 30_000
/** A resume within this window is skipped — the interval keeps things fresh. */
export const WATCH_RESUME_GAP_MS = 10_000

export interface ResumingPollOpts {
  pollMs: number
  resumeGapMs: number
}

export function useResumingPoll(
  enabled: boolean,
  refresh: () => Promise<void>,
  { pollMs, resumeGapMs }: ResumingPollOpts,
): () => Promise<void> {
  const busy = useRef(false)
  const lastAt = useRef(0)
  const resumeQueued = useRef(false)

  const run = useCallback(async () => {
    if (!enabled || busy.current) return
    busy.current = true
    try {
      do {
        resumeQueued.current = false
        try {
          await refresh()
        } catch {
          /* transient failure — keep the last-known state */
        }
        lastAt.current = Date.now()
      } while (resumeQueued.current)
    } finally {
      busy.current = false
    }
  }, [enabled, refresh])

  useEffect(() => {
    if (!enabled) return
    void run()
    const t = setInterval(() => void run(), pollMs)
    const onVis = () => {
      if (document.visibilityState !== 'visible' || Date.now() - lastAt.current < resumeGapMs) return
      if (busy.current) resumeQueued.current = true
      else void run()
    }
    document.addEventListener('visibilitychange', onVis)
    return () => {
      clearInterval(t)
      document.removeEventListener('visibilitychange', onVis)
      resumeQueued.current = false
    }
  }, [enabled, run, pollMs, resumeGapMs])

  return run
}
