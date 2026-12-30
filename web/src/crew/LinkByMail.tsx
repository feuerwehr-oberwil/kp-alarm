import { useState } from 'react'
import { Button } from '../components/Button'
import { crewText } from '../config/copy'
import { ApiError } from '../lib/api'
import { station } from '../lib/station'
import { useCrew } from './context'
import s from './Crew.module.css'

/** ⚠️ Only a clear no counts: a server from before this field does not tell, and refuses by itself. */
export const byMail = () => station().mail !== false

/** A new personal link, sent to the address that the station has. It works without a sign-in: who needs it often has none. */
export function LinkByMail() {
  const { api } = useCrew()
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<{ sent: boolean; text: string } | null>(null)
  const C = crewText().door
  const send = async () => {
    setBusy(true)
    setSaid(null)
    try {
      await api.mailLink(email.trim())
      setSaid({ sent: true, text: C.mailSent })
    } catch (e) {
      const { status, code } = e instanceof ApiError ? e : { status: 0, code: undefined }
      setSaid({ sent: false, text: code === 'no_mail' ? C.mailNone : status === 429 ? C.mailTooMany : status ? crewText().failed : crewText().offline })
    }
    setBusy(false)
  }
  return (
    <form className={s.stack} onSubmit={(e) => { e.preventDefault(); void send() }}>
      <label className="ip-field">
        <span>{C.mailAddress}</span>
        <input type="email" autoComplete="email" autoCapitalize="none" autoCorrect="off" enterKeyHint="send" value={email} onChange={(e) => { setEmail(e.target.value); setSaid(null) }} />
      </label>
      {said && <p className={said.sent ? s.note : 'form-warn'} role={said.sent ? 'status' : 'alert'}>{said.text}</p>}
      <Button type="submit" size="lg" block disabled={busy || said?.sent || !email.includes('@')}>{C.mailSend}</Button>
    </form>
  )
}
