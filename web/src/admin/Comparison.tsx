import { ListGroup, ListRow } from '../components/ListRow'
import { fillTemplate } from '../lib/format'
import type { Wire } from '../lib/wire'
import { adminText } from './text'
import { sourceName } from './way'
import s from './Admin.module.css'

const REASONS = ['phone_does_not_ring', 'no_phone', 'other_group', 'not_on_list', 'switched_off', 'away'] as const

/** The line that opens it: how many people only the other system addressed. */
export function comparisonLine({ provider, people, extra }: Wire<'ComparisonOut'>): string {
  const C = adminText().comparison, system = sourceName(provider)
  const there = people.filter((p) => p.reason !== 'rings').length
  return there ? fillTemplate(C.onlyThere, { n: there, system }) : extra.length ? `${C.extra}: ${extra.length}` : fillTemplate(C.same, { system })
}

/** Whom another alarm system addressed for the same alarm and why no phone rang for them here, and who rang only here. */
export function Comparison({ of: { provider, people, extra } }: { of: Wire<'ComparisonOut'> }) {
  const C = adminText().comparison
  const system = sourceName(provider)
  const rows = [
    ...REASONS.map((reason) => ({ title: C.why[reason], names: people.filter((p) => p.reason === reason).map((p) => p.name ?? p.external_id) })),
    { title: C.extra, names: extra.map((p) => p.name) },
  ].filter((row) => row.names.length)
  return (
    <ListGroup label={rows.length ? fillTemplate(C.title, { system }) : system}>
      {rows.map(({ title, names }) => <ListRow key={title} title={title} end={names.length}><span className={s.names}>{names.join(', ')}</span></ListRow>)}
      {!rows.length && <ListRow title={fillTemplate(C.same, { system })} />}
    </ListGroup>
  )
}
