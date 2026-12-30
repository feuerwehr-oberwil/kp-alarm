import { useEffect } from 'react'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { ListCard, ListRow } from '../components/ListRow'
import { when } from '../crew/words'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { useAdmin } from './state'
import { adminText } from './text'
import { originName } from './way'
import s from './Admin.module.css'

/** The alarms of the last months, those of a trial too; a tap shows who came. */
export function Alarms() {
  const { data: { alarms, at }, reload, ring, show } = useAdmin()
  const T = adminText(), C = T.alarms
  // whoever opens the list wants the alarm of this moment, not that of the last poll
  useEffect(() => { void reload() }, [reload])
  return (
    <>
      <div className={s.head}>
        <h1>{C.title}</h1>
        <Button icon={<Icon id="phone" />} onClick={() => ring(true)}>{T.overview.test}</Button>
        <Button variant="danger" icon={<Icon id="bell" />} onClick={() => ring()}>{T.overview.ring}</Button>
      </div>
      {!alarms.length && <EmptyState icon="bell" title={C.none} sub={C.noneSub} />}
      {alarms.length > 0 && (
        <ListCard>
          {alarms.map((a) => (
            <ListRow key={a.id} title={[a.title, a.address].filter(Boolean).join(', ')} onClick={() => show(a)}
              sub={[when(a.dispatched_at, at), originName(a.origin), a.mode === 'shadow' && T.ring.shadow, a.kind === 'test' ? C.test : fillTemplate(T.ring.counts, { coming: a.counts.coming, no: a.counts.not_coming, open: a.counts.open })].filter(Boolean).join(' · ')} />
          ))}
        </ListCard>
      )}
    </>
  )
}
