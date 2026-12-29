// The texts. German is complete and in the start file; the station's language comes as a chunk laid over
// it, so what a language lacks stays German. Read texts inside a component, never at module level.
import { crewCopy } from './de/crew'
import { words as german, type Words } from './de/words'

/** A translation: same shape, any part may be missing. */
export type Localizable<T> =
  T extends (...args: never[]) => unknown ? T
  : T extends string ? string
  : T extends readonly (infer U)[] ? Localizable<U>[]
  : T extends object ? { [K in keyof T]?: Localizable<T[K]> }
  : T

/** The same shape with any words in it. */
type Loose<T> = T extends string ? string : T extends readonly (infer U)[] ? Loose<U>[] : T extends object ? { [K in keyof T]: Loose<T[K]> } : T
export type CrewCopy = Loose<typeof crewCopy>

const LANGUAGES: Record<string, () => Promise<[{ words: Words }, { crewCopy: Localizable<CrewCopy> }]>> = {
  en: () => Promise.all([import('./en/words'), import('./en/crew')]),
  fr: () => Promise.all([import('./fr/words'), import('./fr/crew')]),
  it: () => Promise.all([import('./it/words'), import('./it/crew')]),
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)

export function overlay<T>(base: T, over: unknown): T {
  if (over === undefined) return base
  if (!isObject(base) || !isObject(over)) return over as T
  return { ...base, ...Object.fromEntries(Object.keys(over).map((k) => [k, overlay(base[k], over[k])])) } as T
}

let locale = 'de-CH'
let shown: { words: Words; crew: CrewCopy['crew'] } = { words: german, crew: crewCopy.crew }

/** The station's language, before the first render. Its chunk not there: German. */
export async function setLocale(wanted: string): Promise<void> {
  const load = LANGUAGES[wanted.split('-')[0].toLowerCase()]
  if (load) {
    const parts = await load().catch(() => null)
    if (!parts) return
    shown = { words: parts[0].words, crew: overlay<CrewCopy>(crewCopy, parts[1].crewCopy).crew }
  }
  locale = wanted
  document.documentElement.lang = wanted
}
/** «de», «en», …: for texts that load on their own. */
export const language = () => locale.split('-')[0].toLowerCase()
/** For dates and sorting. «fr» alone means Switzerland: 24 hours, day before month. */
export const formatLocale = () => (locale.includes('-') ? locale : `${locale}-CH`)

/** Buttons, dialogs, the time wheel, errors. */
export const words = (): Words => shown.words
/** The member's pages. */
export const crewText = (): CrewCopy['crew'] => shown.crew
