import { useRef, type ReactNode } from 'react'
import { station } from '../lib/station'
import { keyboardLift, useFieldInSight, useKeyboardInset } from '../lib/useKeyboardInset'
import s from './Crew.module.css'

/** The one look of every page before «Meine Seite»: logo, title and words from the top, then what to do. */
export function DoorPage({ title, text, problem, children }: {
  title: string
  text?: string | string[]
  /** why the last try did not work */
  problem?: string
  children?: ReactNode
}) {
  const page = useRef<HTMLElement>(null)
  const keys = useKeyboardInset()
  useFieldInSight(page, keys)
  return (
    <main ref={page} className={s.door} style={keyboardLift(keys)}>
      <img className={s.logo} src={station().logo_url ?? '/icons/icon-192.png'} alt="" width="64" height="64" />
      <h1 className={s.pageTitle}>{title}</h1>
      {[text].flat().map((line) => line && <p key={line} className={s.lead}>{line}</p>)}
      {problem && <p className="form-warn" role="alert">{problem}</p>}
      {children}
    </main>
  )
}
