// A message that an officer writes and has not sent. On the device, so that a closed sheet or an app that the phone ends
// takes no words away; the end of the sign-in does (./store).
import { newId } from '../lib/ids'
import { signInMark } from './start'

export interface MessageDraft {
  to: readonly string[]; title: string; text: string; question: boolean
  /** The tries whose answer did not come, with the words they had: the same words go out under the same id, and the
   *  station makes no second message of them. Other words are another message. */
  tries?: readonly { id: string; words: string }[]
  /** the sign-in that it was written under: another one neither sees nor keeps it */
  signIn: string | null
}
const KEY = 'crew.message'
const EMPTY = { to: [], title: '', text: '', question: false }
/** Where the device's storage is full or closed. */
let here: MessageDraft | null = null

export function keptMessage(): MessageDraft {
  const signIn = signInMark()
  let kept = here
  try { kept ??= JSON.parse(localStorage.getItem(KEY) ?? 'null') as MessageDraft | null } catch { /* unreadable */ }
  return kept?.signIn === signIn ? { ...EMPTY, ...kept } : { ...EMPTY, signIn }
}
/** null = sent, or not this member's any more. */
export function keepMessage(draft: MessageDraft | null) {
  if (draft && draft.signIn !== signInMark()) return
  here = null
  try {
    if (draft && (draft.to.length || draft.title || draft.text || draft.question)) localStorage.setItem(KEY, JSON.stringify(draft))
    else localStorage.removeItem(KEY)
  } catch { here = draft }
}

const wordsOf = ({ to, title, text, question }: MessageDraft) => JSON.stringify([[...to].sort(), title.trim(), text.trim(), question])
/** The try of these very words: they went out, and no answer came. */
export const triedAs = (draft: MessageDraft) => draft.tries?.find((t) => t.words === wordsOf(draft))

/** The draft with the try that goes out now, and the id of that. */
export function tryOf(draft: MessageDraft): { sent: MessageDraft; id: string } {
  const known = triedAs(draft)
  if (known) return { sent: draft, id: known.id }
  const id = newId()
  return { sent: { ...draft, tries: [...draft.tries ?? [], { id, words: wordsOf(draft) }] }, id }
}
export const withoutTry = (draft: MessageDraft, id: string): MessageDraft => ({ ...draft, tries: draft.tries?.filter((t) => t.id !== id) })

/** The station answered the try `id`: `left` stays of the draft. What was written since then stays as it is. */
export function messageAnswered(id: string, left: MessageDraft | null) {
  if (triedAs(keptMessage())?.id === id) keepMessage(left)
}
