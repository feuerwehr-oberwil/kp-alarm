// What the server sends and takes under /api/crew.
import type { MultiPolygon, Polygon } from 'geojson'
import type { CrewAnswer } from '../lib/native/crewPhone'

export interface AlarmGroup { key: string; name: string; short: string | null; available: number; total: number; alarmed: boolean }
export interface ServerAlarm {
  id: string
  rev: number
  kind: 'alarm' | 'standdown' | 'test'
  title: string
  address: string
  text: string
  lat: number | null
  lng: number | null
  groups: string[]
  dispatched_at: string
  closed_at: string | null
  my_answer: CrewAnswer | null
  counts: { coming: number; not_coming: number; open: number }
  /** names; null = this member does not see them */
  coming: string[] | null
  alarm_groups: AlarmGroup[] | null
  next_group: string | null
}
export interface CrewEvent {
  uid: string
  title: string
  start: string
  end: string
  all_day: boolean
  place: string
  text: string
  cancelled: boolean
  note: string | null
  attachments: string[]
}
export interface CrewMessage {
  id: string
  title: string
  text: string
  author: string | null
  mine: boolean
  created_at: string
  choices: string[]
  answer_until: string | null
  read: boolean
  my_choice: string | null
}
export interface CrewStatus {
  available: boolean
  source: 'absence' | 'manual' | 'location' | 'default'
  since: string | null
  until: string | null
  absences: { id: string; from: string; to: string }[]
}
export interface Device {
  id: string
  platform: 'android' | 'ios' | 'web'
  app_version: string
  checks: Record<string, boolean>
  rings: boolean
  registered: boolean
  muted: boolean
  last_seen_at: string
}
export interface Me {
  person: { id: string; name: string }
  groups: { key: string; name: string; short: string | null; kind: string }[]
  officer: boolean
  rings: boolean
  devices: Device[]
  status: CrewStatus
  alarms_open: ServerAlarm[]
  next_events: CrewEvent[]
  messages: CrewMessage[]
  has_calendar: boolean
  home_area_version: string | null
}
export interface HomeArea { version: string; area: Polygon | MultiPolygon }
export interface Availability {
  groups: { key: string; name: string; short: string | null; available: number; away: number; unknown: number }[]
  /** null = this member does not see the names */
  people: { person_id: string; name: string; available: boolean | null; since: string | null; until: string | null }[] | null
}
export interface TargetGroup { key: string; name: string; short: string | null; kind: string; people: number }
export interface MessageAnswers {
  id: string
  title: string
  choices: string[]
  answer_until: string | null
  people: { person_id: string; name: string; read: boolean; choice: string | null; answered_at: string | null }[]
}

export interface AnswerIn { answer: CrewAnswer; at: string }
export interface StatusIn { available: boolean; until?: string | null; source: 'manual' | 'location'; at: string }
export interface AbsenceIn { from: string; to: string }
export interface MessageIn { title: string; text?: string; group_keys?: string[]; choices?: string[]; answer_until?: string | null }
