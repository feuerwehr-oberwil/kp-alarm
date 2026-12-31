// The personal links made since the page opened. ⚠️ A link signs its reader in: it stands here until the page
// closes, and in no log.
import { useEffect, useState } from 'react'
import { Button } from '../components/Button'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'
import { confirmDialog, toast } from '../lib/ui'
import type { Invite } from './state'
import { adminText } from './text'
import s from './Admin.module.css'

/** `open`: with the QR code at once. */
export function InviteList({ invites, open = invites.length === 1, onNew }: { invites: Invite[]; open?: boolean; onNew: (invite: Invite) => void }) {
  return (
    <div className={s.stack}>
      <p className="ip-hint">{adminText().people.invitesCaption}</p>
      <ul className={s.invites}>{invites.map((i) => <InviteRow key={i.invite_id} invite={i} open={open} onNew={() => onNew(i)} />)}</ul>
    </div>
  )
}

function InviteRow({ invite: { name, state, mail, url }, open, onNew }: { invite: Invite; open: boolean; onNew: () => void }) {
  const [qr, setQr] = useState(open)
  const C = adminText().people
  const said = state === 'used' ? C.used : state === 'ended' ? C.ended : mail ? C.mail[mail] : ''
  const copy = async (link: string) => {
    try { await navigator.clipboard.writeText(link); toast(C.copied, { tone: 'success' }) } catch { toast(C.copyFailed, { tone: 'fail' }) }
  }
  return (
    <li>
      <div className={s.inviteHead}><strong>{name}</strong><span className={cx(mail === 'not_sent' && s.attention)}>{said}</span></div>
      {url && (
        <>
          {qr && <QrCode url={url} />}
          <div className={s.acts}>
            {!qr && <Button icon={<Icon id="qr" />} onClick={() => setQr(true)}>{C.qr}</Button>}
            <Button onClick={() => void copy(url)}>{C.copyLink}</Button>
            <Button variant="quiet" onClick={() => void confirmDialog({ message: C.newLinkAsk, confirmLabel: C.newLink }).then((yes) => { if (yes) onNew() })}>{C.newLink}</Button>
          </div>
        </>
      )}
    </li>
  )
}

function QrCode({ url }: { url: string }) {
  /** null = its part did not load */
  const [image, setImage] = useState<string | null>('')
  useEffect(() => {
    // white around it in the dark too: a camera needs the quiet zone
    void import('qrcode').then((qr) => qr.toDataURL(url, { width: 480, margin: 2 })).then(setImage, () => setImage(null))
  }, [url])
  if (image === null) return <p className="form-warn" role="alert">{adminText().people.qrFailed}</p>
  return image ? <img className={s.qr} src={image} alt={adminText().people.qr} width="240" height="240" /> : <span className={s.qr} />
}
