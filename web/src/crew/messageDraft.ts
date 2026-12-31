// A message that an officer writes and has not sent. On the device, so that a closed sheet or an app that the phone ends
// takes no words away; the end of the sign-in does (./store).
import { newId } from '../lib/ids'
import { signInMark } from './start'

export interface MessageDraft {
  to: readonly string[]; title: string; text: string; question: boolean
  /** The try whose answer did not come, with the words it had: the same words go out under the same id, and the station
   *  makes no second message of them. Other words are another message. */
  tried?: { id: string; words: string }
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

/** The station answered these words: `left` stays of them. What was written since then stays as it is. */
export function messageAnswered(sent: MessageDraft, left: MessageDraft | null) {
  const kept = keptMessage()
  if (kept.signIn === sent.signIn && kept.tried?.id === sent.tried?.id && isTried(kept)) keepMessage(left)
}

const wordsOf = ({ to, title, text, question }: MessageDraft) => [[...to].sort(), title.trim(), text.trim(), question]
/** These very words went out, and no answer came. */
export const isTried = (draft: MessageDraft) => draft.tried?.words === JSON.stringify(wordsOf(draft))

/** The draft with the try that goes out now. */
export function tryOf(draft: MessageDraft): MessageDraft & { tried: { id: string; words: string } } {
  return { ...draft, tried: isTried(draft) && draft.tried ? draft.tried : { id: newId(), words: JSON.stringify(wordsOf(draft)) } }
}
