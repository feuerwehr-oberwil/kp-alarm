// A message that an officer writes and has not sent. On the device, so that a closed sheet or an app that the phone ends
// takes no words away; the end of the sign-in does (./store).
import { newId } from '../lib/ids'

export interface MessageDraft {
  to: readonly string[]; title: string; text: string; question: boolean
  /** The try whose answer did not come, with the words it had: the same words go out under the same id, and the station
   *  makes no second message of them. Other words are another message. */
  tried?: { id: string; words: string }
}
const KEY = 'crew.message'
const EMPTY: MessageDraft = { to: [], title: '', text: '', question: false }
/** Where the device's storage is full or closed. */
let here: MessageDraft | null = null

export function keptMessage(): MessageDraft {
  try { return { ...EMPTY, ...JSON.parse(localStorage.getItem(KEY) ?? 'null') as MessageDraft | null, ...here } } catch { return here ?? EMPTY }
}
/** null = sent, or not this member's any more. */
export function keepMessage(draft: MessageDraft | null) {
  here = null
  try {
    if (draft && (draft.to.length || draft.title || draft.text || draft.question)) localStorage.setItem(KEY, JSON.stringify(draft))
    else localStorage.removeItem(KEY)
  } catch { here = draft }
}

/** The draft with the try that goes out now. */
export function tryOf({ tried, ...draft }: MessageDraft): MessageDraft & { tried: { id: string; words: string } } {
  const words = JSON.stringify([[...draft.to].sort(), draft.title.trim(), draft.text.trim(), draft.question])
  return { ...draft, tried: tried?.words === words ? tried : { id: newId(), words } }
}
