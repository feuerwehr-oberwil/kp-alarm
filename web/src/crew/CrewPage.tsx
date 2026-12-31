import { useState, type ReactNode } from 'react'
import { IconButton } from '../components/Button'
import { crewText } from '../config/copy'
import { Icon } from '../lib/icons'
import { usePlace } from './usePlace'
import s from './Crew.module.css'

/** The frame of every page behind «Meine Seite»: one line with the way back and the title, which stays, and what the
 *  page holds. */
export function CrewPage({ title, onBack, children }: { title: string; onBack: () => void; children: ReactNode }) {
  // a title can count
  const [name] = useState(title)
  const place = usePlace(name)
  return (
    <main ref={place} className={s.page}>
      <header className={s.pageHead}>
        <IconButton label={crewText().title} onClick={onBack}><Icon id="chevron-left" /></IconButton>
        <h1>{title}</h1>
      </header>
      <div className={s.body}>{children}</div>
    </main>
  )
}
