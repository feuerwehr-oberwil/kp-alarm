// The admin page: who is signed in, the frame with its four pages, and the sheets over them.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button } from '../components/Button'
import { Safely } from '../components/Later'
import { NoticePage } from '../components/NoticePage'
import { Splash } from '../components/Splash'
import { brand } from '../config/brand'
import { words } from '../config/copy'
import { cx } from '../lib/cx'
import { fillTemplate, formatTime } from '../lib/format'
import { Icon, IconSprite, type IconId } from '../lib/icons'
import { station } from '../lib/station'
import { useTheme } from '../lib/theme'
import { Overlays } from '../lib/ui'
import { Alarms } from './Alarms'
import { adminApi } from './api'
import { Connections } from './Connections'
import { Door } from './Door'
import { Overview } from './Overview'
import { People, PersonSheet } from './People'
import { RingSheet, WhoComes, type Shown } from './RingSheet'
import { AdminContext, PAGES, useAdminState, type Admin, type AdminData, type Invite, type Page } from './state'
import { adminText } from './text'
import s from './Admin.module.css'

const ICONS: Record<Page, IconId> = { overview: 'gauge', people: 'people', alarms: 'bell', connections: 'link' }
const PATH = '/admin'
const pageOf = (path: string): Page => PAGES.find((p) => path === `${PATH}/${p}`) ?? 'overview'

/** `alarm`: the one to open first. */
export function AdminApp({ secret: link, alarm }: { secret: string; alarm: string | null }) {
  useTheme(station().center)
  const [secret, setSecret] = useState(link)
  const { state, reload, run } = useAdminState()
  const { data } = state
  const signedIn = async () => { setSecret(''); await reload() }
  return (
    <>
      <IconSprite />
      <Safely>{secret || state.out ? <Door secret={secret} onUsed={() => setSecret('')} onIn={signedIn} />
        : data ? <Frame first={alarm} data={data} lost={state.lost} reload={reload} run={run} />
        : state.lost ? <NoticePage title={words().offline.title} hint={adminText().shell.loadFailed} onRetry={() => void reload()} />
        : <Splash />}</Safely>
      <Overlays />
    </>
  )
}

type Open = { is: 'ring'; test: boolean } | { is: 'answers'; alarm: Shown } | null

function Frame({ first, data, lost, reload, run }: { first: string | null; data: AdminData; lost: boolean } & Pick<Admin, 'reload' | 'run'>) {
  const [page, setPage] = useState(() => pageOf(location.pathname))
  const [quiet, setQuiet] = useState(false)
  const [open, setOpen] = useState<Open>(() => { const alarm = data.alarms.find((a) => a.id === first); return alarm ? { is: 'answers', alarm } : null })
  const [person, setPerson] = useState<string | null>(null)
  const [invites, setInvites] = useState<Invite[]>([])
  useEffect(() => {
    const back = () => setPage(pageOf(location.pathname))
    window.addEventListener('popstate', back)
    return () => window.removeEventListener('popstate', back)
  }, [])
  const go = useCallback((to: Page, onlyQuiet = false) => {
    history.pushState(null, '', to === 'overview' ? PATH : `${PATH}/${to}`)
    setQuiet(onlyQuiet)
    setPage(to)
  }, [])
  const admin = useMemo((): Admin => ({
    data, reload, run, go, invites,
    ring: (test = false) => setOpen({ is: 'ring', test }),
    show: (alarm) => setOpen({ is: 'answers', alarm }),
    openPerson: setPerson,
    addInvites: (made) => setInvites((old) => [...made, ...old.filter((o) => !made.some((m) => m.person_id === o.person_id))]),
  }), [data, reload, run, go, invites])
  const T = adminText().shell
  const { mode } = data.me
  const member = data.people.find((m) => m.person_id === person)
  const signOut = <Button onClick={() => void run(adminApi.signOut)}>{T.signOut}</Button>
  return (
    <AdminContext value={admin}>
      <div className={s.frame}>
        <header className={s.top}>
          <b>{brand.name}</b><span className={s.sub}>{T.subtitle}</span>
          <span className={cx(s.lamp, s.mode, mode === 'live' ? s.ok : mode === 'shadow' ? s.warn : s.err)} title={T.modeText[mode]}>{T.mode[mode]}</span>
          <span className={s.wide}>{signOut}</span>
        </header>
        <nav className={s.nav} aria-label={T.subtitle}>
          {PAGES.map((p) => <button key={p} type="button" aria-current={p === page ? 'page' : undefined} onClick={() => go(p)}><Icon id={ICONS[p]} /><span>{T.pages[p]}</span></button>)}
        </nav>
        <main key={page} className={s.main}>
          {lost && <p className="form-warn" role="status"><Icon id="cloud-off" /><span className="form-warn-text">{fillTemplate(T.old, { when: formatTime(new Date(data.at)) })}</span></p>}
          {page === 'overview' && <Overview />}
          {page === 'people' && <People quiet={quiet} onQuiet={setQuiet} />}
          {page === 'alarms' && <Alarms />}
          {page === 'connections' && <><Connections /><div className={s.narrow}>{signOut}</div></>}
        </main>
      </div>
      {open?.is === 'ring' && <RingSheet test={open.test} onShow={(alarm) => setOpen({ is: 'answers', alarm })} onClose={() => setOpen(null)} />}
      {open?.is === 'answers' && <WhoComes alarm={open.alarm} onAnother={() => setOpen({ is: 'ring', test: false })} onClose={() => { setOpen(null); void reload() }} />}
      {member && <PersonSheet member={member} onClose={() => setPerson(null)} />}
    </AdminContext>
  )
}
