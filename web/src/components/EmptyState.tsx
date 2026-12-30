import type { ReactNode } from 'react'
import { Icon, type IconId } from '../lib/icons'

/** Shared empty state for destination surfaces (a modal/panel you navigated to that is genuinely empty).
 * EmptyState is for a list with nothing in it yet. */
export function EmptyState({ icon, title, sub, action, className }: {
  icon?: IconId
  title: string
  sub?: string
  action?: ReactNode
  className?: string
}) {
  return (
    <div className={`empty-state${className ? ` ${className}` : ''}`}>
      {icon && <span className="empty-state-icon"><Icon id={icon} /></span>}
      <div className="empty-state-title">{title}</div>
      {sub && <div className="empty-state-sub">{sub}</div>}
      {action && <div className="empty-state-act">{action}</div>}
    </div>
  )
}
