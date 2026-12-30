import { crewText } from '../config/copy'
import type { IconId } from '../lib/icons'
import type { CrewAlarm } from './alarms'

/** What the member answered, in words and as an icon. ⚠️ One that the station does not have must never look sent. */
export function answerLook({ answer, unsent }: CrewAlarm): { icon: IconId; text: string } {
  const C = crewText().alarm
  const comes = answer === 'coming'
  if (unsent) return { icon: 'cloud-off', text: comes ? C.youComeUnsent : C.youDontUnsent }
  return comes ? { icon: 'check', text: C.youCome } : { icon: 'close', text: C.youDont }
}
