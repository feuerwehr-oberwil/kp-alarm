import type { ReactNode } from 'react'

/** The action row at the foot of a sheet — ONE element for every sheet that has one: drawn by <Sheet>
 * (`footer`), and worn by each bespoke frame whose footer is its bottom edge on a phone. */
export function SheetFoot({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={className ? `ui-sheet-foot ${className}` : 'ui-sheet-foot'}>{children}</div>
}
