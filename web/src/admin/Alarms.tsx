import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { ListCard, ListRow } from '../components/ListRow'
import { ShellLoader } from '../components/ShellLoader'
import { NoticePage } from '../components/NoticePage'
import { words } from '../config/copy'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { useFetched } from '../lib/useFetched'
import { adminApi } from './api'
import { ALARM_DAYS, useAdmin } from './state'
import { adminText } from './text'
import { ago, originName } from './way'
import s from './Admin.module.css'

/** The alarms of the last months, those of a trial too; a tap shows who came. */
export function Alarms() {
  const { data: { at }, ring, show } = useAdmin()
  const { data: alarms, failed, reload } = useFetched(() => adminApi.alarms(ALARM_DAYS))
  const T = adminText(), C = T.alarms
  return (
    <>
      <div className={s.head}>
        <h1>{C.title}</h1>
        <Button icon={<Icon id="phone" />} onClick={() => ring(true)}>{T.overview.test}</Button>
        <Button variant="danger" icon={<Icon id="bell" />} onClick={() => ring()}>{T.overview.ring}</Button>
      </div>
      {!alarms && (failed ? <NoticePage title={words().offline.title} onRetry={() => void reload()} /> : <ShellLoader />)}
      {alarms && !alarms.length && <EmptyState icon="bell" title={C.none} sub={C.noneSub} />}
      {!!alarms?.length && (
        <ListCard>
          {alarms.map((a) => (
            <ListRow key={a.id} title={[a.title, a.address].filter(Boolean).join(', ')} onClick={() => show(a)}
              sub={[ago(a.dispatched_at, at), originName(a.origin), a.mode === 'shadow' && T.ring.shadow, a.kind === 'test' ? C.test : fillTemplate(T.ring.counts, { coming: a.counts.coming, no: a.counts.not_coming, open: a.counts.open })].filter(Boolean).join(' · ')} />
          ))}
        </ListCard>
      )}
    </>
  )
}
