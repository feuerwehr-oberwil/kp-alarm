import { memo, type ReactNode } from 'react'

const SYMBOLS = {
  gauge: <><circle cx="12" cy="10.5" r="7" /><path d="M12 10.5 15.4 7.9" /><circle cx="12" cy="10.5" r="1.2" fill="currentColor" stroke="none" /><path d="M10.7 17.4h2.6v1.6a1.3 1.3 0 0 1-2.6 0z" /><path d="M12 4.6v1.3M17.6 8.7l-1.2.5M6.4 8.7l1.2.5" stroke-opacity=".55" /></>,
  radio: <><circle cx="12" cy="12" r="2" /><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M6 6a9 9 0 0 0 0 12M18 6a9 9 0 0 1 0 12" /></>,
  device: <><rect x="5" y="3" width="14" height="18" rx="2.5" /><path d="M10.5 17.5h3" /></>,
  plus: <><path d="M12 5v14M5 12h14" /></>,
  qr: <><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><path d="M14 14h3v3h-3zM20 14v3M17 20h4M14 20h1" /></>,
  pen: <><path d="M4 20l3.5-1 11-11-2.5-2.5L5 16.5z" /><path d="M14 6.5 17.5 10" /></>,
  people: <><circle cx="9" cy="8" r="3.2" /><path d="M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5" /><path d="M16 5.2a3 3 0 0 1 0 5.8M21 20c0-2.6-1.6-4.5-4.2-5.1" /></>,
  scan: <><path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3" /><rect x="8" y="8" width="3" height="3" /><rect x="13" y="8" width="3" height="3" /><rect x="8" y="13" width="3" height="3" /></>,
  locate: <><circle cx="12" cy="12" r="6" /><path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3" /><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none" /></>,
  map: <><path d="M9 4 3 6.5v14L9 18l6 2.5 6-2.5v-14L15 6.5z" /><path d="M9 4v14M15 6.5v14" /></>,
  doc: <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4M9 12.5h6M9 16h6" /></>,
  link: <><path d="M10.3 13.7a4.2 4.2 0 0 0 6 0l2.8-2.8a4.2 4.2 0 0 0-6-6l-1.6 1.6" /><path d="M13.7 10.3a4.2 4.2 0 0 0-6 0l-2.8 2.8a4.2 4.2 0 0 0 6 6l1.6-1.6" /></>,
  warn: <><path d="M12 3.5 22 20.5H2z" /><path d="M12 10v4.5" /><circle cx="12" cy="17.7" r=".4" /></>,
  search: <><circle cx="11" cy="11" r="7" /><path d="M16 16l5 5" /></>,
  close: <><path d="M6 6l12 12M18 6 6 18" /></>,
  mail: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m3.5 7 8.5 6.5L20.5 7" /></>,
  'calendar-add': <><rect x="3" y="5" width="18" height="16" rx="2.5" /><path d="M3 10h18M8 3v4M16 3v4M12 13v5M9.5 15.5h5" /></>,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3.5 2" /></>,
  check: <><path d="M5 12.5 10 17 19 7" stroke-width="2.2" /></>,
  checklist: <><path d="M8.5 4.5h-2a1 1 0 0 0-1 1V20a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V5.5a1 1 0 0 0-1-1h-2" /><rect x="8.5" y="3" width="7" height="3.5" rx="1" /><path d="M8.8 12l2 2 4.4-4.6M8.8 17.4l2 2 4.4-4.6" /></>,
  play: <><path d="M7 4.8 19 12 7 19.2z" fill="currentColor" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /></>,
  chevron: <><path d="M9 6l6 6-6 6" /></>,
  'chevron-left': <><path d="M15 6l-6 6 6 6" /></>,
  polygon: <><path d="M12 3.5 20 9 17 19.5 7 19.5 4 9z" /><circle cx="12" cy="3.5" r="1.5" fill="currentColor" stroke="none" /><circle cx="20" cy="9" r="1.5" fill="currentColor" stroke="none" /><circle cx="17" cy="19.5" r="1.5" fill="currentColor" stroke="none" /><circle cx="7" cy="19.5" r="1.5" fill="currentColor" stroke="none" /><circle cx="4" cy="9" r="1.5" fill="currentColor" stroke="none" /></>,
  bell: <><path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z" /><path d="M9.5 19a2.5 2.5 0 0 0 5 0" /></>,
  'bell-off': <><path d="M3 3l18 18" /><path d="M8.2 6.1A6 6 0 0 1 18 11v5l1.8 1.8M6 11.4V16l-2 2h12.6" /><path d="M9.5 19a2.5 2.5 0 0 0 5 0" /></>,
  shield: <><path d="M12 3.2 19 6v5.4c0 4.3-2.9 7.6-7 9.4-4.1-1.8-7-5.1-7-9.4V6z" /><path d="m9 11.8 2.2 2.2 4-4.2" /></>,
  speaker: <><path d="M4 9.5v5h3.2L12 18.5v-13L7.2 9.5z" /><path d="M15.2 9a4.2 4.2 0 0 1 0 6M17.8 6.4a8 8 0 0 1 0 11.2" /></>,
  battery: <><rect x="3" y="7.5" width="16" height="9" rx="2" /><path d="M21.5 10.5v3" /><path d="M6.2 10.5v3M9.4 10.5v3" stroke-width="2.2" /></>,
  gear: <><circle cx="12" cy="12" r="3.1" /><path d="M19.4 13.5a1.7 1.7 0 0 0 .34 1.87l.05.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-2.87 1.2V21a2 2 0 0 1-4 0v-.08a1.7 1.7 0 0 0-2.88-1.21l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 1.2-2.87H3a2 2 0 0 1 0-4h.09a1.7 1.7 0 0 0 1.2-2.88l-.05-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 2.87-1.2V3a2 2 0 0 1 4 0v.09a1.7 1.7 0 0 0 2.88 1.2l.06-.05a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-1.2 2.87V10.5a1.7 1.7 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.08a1.7 1.7 0 0 0-1.52.99z" /></>,
  'cloud-off': <><path d="M7 18a4 4 0 0 1-.5-7.97 5.5 5.5 0 0 1 10.6-1.06A3.75 3.75 0 0 1 17 18z" /><path d="M3 3l18 18" /></>,
  stop: <><rect x="6.5" y="6.5" width="11" height="11" rx="1.5" /></>,
  phone: <><path d="M21 16.4v2.6a1.9 1.9 0 0 1-2.1 1.9 18.9 18.9 0 0 1-8.2-2.9 18.6 18.6 0 0 1-5.7-5.7A18.9 18.9 0 0 1 2.1 4.1 1.9 1.9 0 0 1 4 2h2.6a1.9 1.9 0 0 1 1.9 1.6c.12.9.34 1.8.66 2.7a1.9 1.9 0 0 1-.43 2L7.6 9.5a15.2 15.2 0 0 0 5.7 5.7l1.2-1.2a1.9 1.9 0 0 1 2-.43c.86.32 1.76.54 2.67.66A1.9 1.9 0 0 1 21 16.4z" /></>,
  trash: <><path d="M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13M10 11v6M14 11v6" /></>,
  move: <><path d="M12 3v18M3 12h18M12 3l-3 3M12 3l3 3M12 21l-3-3M12 21l3-3M3 12l3-3M3 12l3 3M21 12l-3-3M21 12l-3 3" /></>,
  undo: <><path d="M9 7 4 12l5 5" /><path d="M4 12h11a5 5 0 0 1 0 10h-2" /></>,
} satisfies Record<string, ReactNode>

/** ⚠️ An icon that is not in the list draws nothing and says nothing, so its name is a type. */
export type IconId = keyof typeof SYMBOLS
const VIEW: Partial<Record<string, string>> = { 'cloud-off': '-1 -2 26 26' }

/** The line icons, once per page. `display: none`, not a box of 0×0: hidden shapes cost no style work. */
export const IconSprite = memo(function IconSprite() {
  return (
    <svg style={{ display: 'none' }} aria-hidden>
      {Object.entries(SYMBOLS).map(([id, shape]) => <symbol key={id} id={id} viewBox={VIEW[id] ?? '0 0 24 24'}>{shape}</symbol>)}
    </svg>
  )
})

export const Icon = memo(function Icon({ id, className }: { id: IconId; className?: string }) {
  return <svg className={className ? `i ${className}` : 'i'} aria-hidden><use href={`#${id}`} /></svg>
})
