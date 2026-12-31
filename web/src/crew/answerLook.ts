import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import type { IconId } from '../lib/icons'
import type { CrewAlarm } from './alarms'

/** What the member answered to a running alarm, in words and as an icon. ⚠️ One that the station does not have must never look sent. */
export function answerLook({ answer, unsent }: CrewAlarm): { icon: IconId; text: string } {
  const C = crewText().alarm
  const comes = answer === 'coming'
  if (unsent) return { icon: 'cloud-off', text: comes ? C.youComeUnsent : C.youDontUnsent }
  return comes ? { icon: 'check', text: C.youCome } : { icon: 'close', text: C.youDont }
}

/** The answer to an alarm that is over, null = none. One that the station does not have still says so. */
export function pastAnswer(alarm: CrewAlarm): string | null {
  const C = crewText().alarm
  if (alarm.unsent) return answerLook(alarm).text
  return alarm.answer && fillTemplate(C.yourAnswer, { answer: alarm.answer === 'coming' ? C.coming : C.notComing })
}
