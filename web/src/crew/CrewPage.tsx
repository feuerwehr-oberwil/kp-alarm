import type { ReactNode } from 'react'
import { BackRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { usePlace } from './usePlace'
import s from './Crew.module.css'

/** The frame of every page behind «Meine Seite»: the way back, the title, what the page holds. */
export function CrewPage({ title, onBack, children }: { title: string; onBack: () => void; children: ReactNode }) {
  const place = usePlace(title)
  return (
    <main ref={place} className={s.page}>
      <BackRow label={crewText().title} onClick={onBack} />
      <div className={s.body}>
        <h1 className={s.pageTitle}>{title}</h1>
        {children}
      </div>
    </main>
  )
}
