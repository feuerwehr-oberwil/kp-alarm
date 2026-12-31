import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import { outcomeKey, type Order } from './ring'
import { leftOut, phoneCount } from './words'
import s from './Ring.module.css'

/** How an order went, in a sentence or two. */
export function OrderSaid({ order }: { order: Order }) {
  const C = crewText().ring, key = outcomeKey(order)
  const left = leftOut(order.without_phone, order.not_on_list ?? 0)
  return (
    <p role="status" className={key === 'all' ? s.note : 'form-warn'} data-outcome={key}>
      {[fillTemplate(C[key], { phones: phoneCount(order.phones), left }), key === 'again' && left && `${left}.`, !!order.away && fillTemplate(C.awaySaid, { n: order.away })].filter(Boolean).join(' ')}
    </p>
  )
}
