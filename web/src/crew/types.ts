// What the server sends and takes under /api/crew, by the names the member's pages use.
import type { Wire } from '../lib/wire'

export type AlarmGroup = Wire<'AlarmGroupOut'>
export type ServerAlarm = Wire<'AlarmOut'>
export type CrewEvent = Wire<'EventOut'>
export type CrewMessage = Wire<'MessageOut'>
export type CrewStatus = Wire<'StatusOut'>
export type Device = Wire<'DeviceOut'>
export type Me = Wire<'MeOut'>
export type HomeArea = Wire<'HomeAreaOut'>
export type Availability = Wire<'AvailabilityOut'>
export type TargetGroup = Wire<'TargetGroup'>
export type MessageAnswers = Wire<'MessageAnswersOut'>

export type AnswerIn = Wire<'AnswerIn'>
export type StatusIn = Wire<'StatusIn'>
export type AbsenceIn = Wire<'AbsenceIn'>
export type MessageIn = Omit<Wire<'MessageIn'>, 'external_ref' | 'person_external_ids'>
