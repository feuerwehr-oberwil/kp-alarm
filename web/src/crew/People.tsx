import { ListGroup, ListRow } from '../components/ListRow'
import { ShellLoader } from '../components/ShellLoader'
import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import type { Wire } from '../lib/wire'
import { useCrew } from './context'
import { CrewPage } from './CrewPage'
import { NotLoaded } from './NotLoaded'
import { untilWord } from './words'
import { useFetched } from './useFetched'
import s from './People.module.css'

type Person = Wire<'AvailabilityOut'>['people'][number]
type Group = Wire<'AvailabilityOut'>['groups'][number]
/** The colours of the page: `y` there, `n` away, `q` nobody knows. */
const kindOf = (p: Person) => (p.available === null ? 'q' : p.available ? 'y' : 'n')
const initials = (name: string) => name.split(/\s+/).map((w) => [...w][0]).slice(0, 2).join('').toUpperCase()

/** «3 weg · 2 unbekannt», what is not zero. */
function others(away: number, unknown: number) {
  const C = crewText().people
  return [away > 0 && fillTemplate(C.awayN, { n: away }), unknown > 0 && fillTemplate(C.unknownN, { n: unknown })].filter((w) => w !== false)
}

const R = 44, ROUND = 2 * Math.PI * R, GAP = 3
/** Everybody as one ring, with the number of those who are there in it. The words beside it say the same. */
function Ring({ here, away, unknown }: { here: number; away: number; unknown: number }) {
  const all = here + away + unknown
  const parts = ([['y', here, 0], ['n', away, here], ['q', unknown, here + away]] as const).filter(([, n]) => n > 0)
  const gap = parts.length > 1 ? GAP : 0
  return (
    <svg className={s.ring} viewBox="0 0 104 104" aria-hidden>
      {parts.map(([kind, n, before]) => (
        <circle key={kind} data-kind={kind} cx="52" cy="52" r={R} strokeDasharray={`${Math.max((ROUND * n) / all - gap, 1)} ${ROUND}`} strokeDashoffset={(-ROUND * before) / all} transform="rotate(-90 52 52)" />
      ))}
      <text x="52" y="63" textAnchor="middle">{here}</text>
    </svg>
  )
}

function GroupBar({ group: { name, available, away, unknown } }: { group: Group }) {
  const rest = others(away, unknown).join(' · ')
  return (
    <div className={s.group}>
      <span>{name}</span><span className={s.quiet}>{fillTemplate(crewText().people.of, { n: available, all: available + away + unknown })}</span>
      <div className={s.bar} role={rest ? 'img' : undefined} aria-label={rest || undefined}>
        {([['y', available], ['n', away], ['q', unknown]] as const).map(([kind, n]) => n > 0 && <i key={kind} data-kind={kind} style={{ flexGrow: n }} />)}
      </div>
    </div>
  )
}

/** «Wer ist da»: how many, per alarm group, and the names. For officers only, also at the station's door. */
export function PeopleScreen({ onBack }: { onBack: () => void }) {
  const { api, state } = useCrew()
  const { data, failed, reload } = useFetched(api.availability)
  const C = crewText().people
  const of = (kind: string) => data?.people.filter((p) => kindOf(p) === kind) ?? []
  const lists = [['y', C.here, of('y')], ['n', C.away, of('n')], ['q', C.unknown, of('q')]] as const
  const [here, away, unknown] = lists.map(([, , people]) => people.length)
  return (
    <CrewPage title={C.title} onBack={onBack}>
      {failed && <NotLoaded some={!!data} onAgain={reload} />}
      {!data && !failed && <ShellLoader />}
      {data && data.people.length > 0 && (
        <div className={`list-card ${s.top}`}>
          <Ring here={here} away={away} unknown={unknown} />
          <div>
            <strong>{fillTemplate(here === 1 ? C.summaryOne : C.summary, { n: here, all: data.people.length })}</strong>
            {away > 0 && <span className={s.quiet}><i data-kind="n" />{fillTemplate(C.awayN, { n: away })}</span>}
            {unknown > 0 && <span className={s.quiet}><i data-kind="q" />{fillTemplate(C.unknownN, { n: unknown })}</span>}
          </div>
        </div>
      )}
      {data && data.groups.length > 0 && <div className={`list-card ${s.groups}`}>{data.groups.map((g) => <GroupBar key={g.key} group={g} />)}</div>}
      {lists.map(([kind, label, people]) => people.length > 0 && (
        <ListGroup key={kind} label={label} count={people.length}>
          {people.map((p) => <ListRow key={p.person_id} lead={<span className={s.face} data-kind={kind} aria-hidden>{initials(p.name)}</span>} title={p.name} end={kind === 'n' && p.until ? fillTemplate(C.until, { when: untilWord(p.until, state.now) }) : undefined} />)}
        </ListGroup>
      ))}
    </CrewPage>
  )
}
