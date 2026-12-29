// The way in: a link by mail. ⚠️ It works once, and only a tap uses it: a mail scanner opens links too.
import { useState } from 'react'
import { Button } from '../components/Button'
import { ApiError } from '../lib/api'
import { station } from '../lib/station'
import { adminApi } from './api'
import { adminText } from './text'
import s from './Admin.module.css'

/** `secret` = the one of the link somebody opened, '' = none. */
export function Door({ secret, onUsed, onIn }: { secret: string; onUsed: () => void; onIn: () => Promise<void> }) {
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const C = adminText().door
  const attempt = async (act: () => Promise<unknown>) => {
    setBusy(true)
    setProblem('')
    try { await act() } catch (e) {
      setProblem(e instanceof ApiError ? e.detail : String(e))
      if (e instanceof ApiError && e.status === 401) onUsed()
    }
    setBusy(false)
  }
  return (
    <main className={s.door}>
      <img src={station().logo_url ?? '/icons/icon-192.png'} alt="" width="64" height="64" />
      <h1>{C.title}</h1>
      <p>{station().name}</p>
      {problem && <p className="form-warn" role="alert">{problem}</p>}
      {secret ? (
        <>
          <p>{C.welcome}</p>
          <Button variant="primary" size="lg" block disabled={busy} onClick={() => void attempt(async () => { await adminApi.signIn(secret); await onIn() })}>{busy ? C.signingIn : C.signIn}</Button>
        </>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); void attempt(async () => { await adminApi.askLink(email.trim()); setSent(true) }) }}>
          <p role={sent ? 'status' : undefined}>{sent ? C.sent : C.text}</p>
          <label className="ip-field"><span>{C.email}</span><input type="email" autoComplete="email" enterKeyHint="send" required value={email} onChange={(e) => { setEmail(e.target.value); setSent(false) }} /></label>
          <Button type="submit" variant={sent ? 'secondary' : 'primary'} size="lg" block disabled={busy || !email.trim()}>{sent ? C.again : C.send}</Button>
        </form>
      )}
    </main>
  )
}
