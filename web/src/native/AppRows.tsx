// In the phone apps only: which station this is, the way to another one, and the licences.
import { useState } from 'react'
import { ListCard, ListRow } from '../components/ListRow'
import { stationCopy as C } from '../config/copy/de/station'
import { useCrew } from '../crew/context'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { confirmDialog, toast } from '../lib/ui'
import { leaveStation, stationHost } from './station'
import s from './station.module.css'

export function AppRows() {
  const { store } = useCrew()
  const [licenses, setLicenses] = useState<string | null>(null)
  const host = stationHost()
  if (!host) return null
  const change = async () => {
    if (!await confirmDialog({ title: C.changeTitle, message: fillTemplate(C.changeBody, { host }), confirmLabel: C.changeConfirm, danger: true })) return
    // the station lets go of this phone if it can be reached; the phone forgets the station in any case
    await store.signOut().catch(() => undefined)
    await leaveStation().catch(() => toast(C.changeFailed, { tone: 'fail' }))
  }
  const read = async () => {
    const answer = await fetch('/licenses.txt').catch(() => null)
    setLicenses(answer?.ok ? await answer.text() : C.licensesFailed)
  }
  return (
    <ListCard>
      <ListRow lead={<Icon id="link" />} title={C.change} sub={fillTemplate(C.connected, { host })} onClick={() => void change()} />
      <ListRow lead={<Icon id="doc" />} title={C.licenses} sub={C.licensesSub} onClick={() => void read()} />
      <Sheet open={licenses !== null} title={C.licenses} onClose={() => setLicenses(null)}><pre className={s.licenses}>{licenses}</pre></Sheet>
    </ListCard>
  )
}
