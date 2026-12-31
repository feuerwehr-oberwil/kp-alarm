import type { HTMLAttributes, ReactNode } from 'react'
import { Icon } from '../lib/icons'
import { cx } from '../lib/cx'


/** One row of a list: lead, title with a quiet line under it, end, chevron. A button when it has `onClick`.
 *  `on` = this is where you are. `children` stand under the text, never cut. */
export function ListRow({ lead, title, sub, end, endInTitle, chevron, on, disabled, onClick, className, children, ...rest }: {
  /** the leading slot: a 18px glyph, a hazard chip, a thumbnail, a number – sized by itself */
  lead?: ReactNode
  title: ReactNode
  /** the quiet second line – a device, a reason, a count in words */
  sub?: ReactNode
  /** a short read-out before the chevron – «3 Phasen», «40%», a distance */
  end?: ReactNode
  /** Place the read-out beside the title so details and progress can use the full text width. */
  endInTitle?: boolean
  /** the › at the end; default: shown when the row opens something. With `aria-expanded` it points down, beside the title */
  chevron?: boolean
  on?: boolean
  disabled?: boolean
  onClick?: () => void
  className?: string
  children?: ReactNode
} & Omit<HTMLAttributes<HTMLElement>, 'title' | 'onClick' | 'className' | 'children'>) {
  const heading = <span className="list-row-title">{title}</span>
  const readout = end != null && end !== '' && <span className="list-row-end">{end}</span>
  // it unfolds in its place
  const folds = rest['aria-expanded'] !== undefined
  const arrow = (chevron ?? !!onClick) && <Icon id="chevron" className="list-row-chev" />
  const body = (
    <>
      {lead != null && <span className="list-row-lead">{lead}</span>}
      <span className="list-row-main">
        <span className="list-row-text">
          {endInTitle || folds ? <span className={cx('list-row-heading', folds && 'list-row-fold')}>{heading}{endInTitle && readout}{folds && arrow}</span> : heading}
          {sub != null && sub !== '' && <span className="list-row-sub">{sub}</span>}
          {children}
        </span>
        {!endInTitle && readout}
      </span>
      {!folds && arrow}
    </>
  )
  const cls = cx('list-row', on && 'on', className)
  return onClick
    ? <button type="button" className={cls} onClick={onClick} disabled={disabled} aria-current={on || undefined} {...rest}>{body}</button>
    : <div className={cls} {...rest}>{body}</div>
}

/** Rows on one card with hairlines between them. */
export function ListCard({ className, children, ...rest }: { className?: string; children: ReactNode } & Omit<HTMLAttributes<HTMLDivElement>, 'className'>) {
  return <div className={cx('list-card', className)} {...rest}>{children}</div>
}

/** A labelled group: the eyebrow, then its rows on a `ListCard`. `bare` puts the children straight under the
 * label (photo cards, a grid). */
export function ListGroup({ label, count, end, bare, className, children }: {
  label: string
  /** how many rows the group shows */
  count?: number
  end?: ReactNode
  bare?: boolean
  className?: string
  children: ReactNode
}) {
  return (
    <section className={cx('list-group', className)} aria-label={label}>
      <div className="list-group-label"><span>{label}{count != null && <span className="list-group-count"> {count}</span>}</span>{end != null && <span className="list-group-end">{end}</span>}</div>
      {bare ? children : <ListCard>{children}</ListCard>}
    </section>
  )
}

/** One level up, named by where it goes. */
export function BackRow({ label, onClick, className }: { label: ReactNode; onClick: () => void; className?: string }) {
  return (
    <button type="button" className={cx('back-row', className)} onClick={onClick}>
      <Icon id="chevron-left" />{label}
    </button>
  )
}
