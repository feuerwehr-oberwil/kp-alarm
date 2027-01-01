// What the phone does for a member of the crew, one interface for Android and iOS. The page draws; the phone
// rings, takes answers on its lock screen and watches the area, also with the app closed. The page never sees
// the key. In a browser the part is absent: ⚠️ An area stays on the phone.
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import type { MultiPolygon } from 'geojson'

export type CrewAnswer = 'coming' | 'not_coming'
export type CrewCheck = 'notifications' | 'loud' | 'battery' | 'location'
/** Only on one platform. `time_sensitive` (iPhone): a focus lets the alarm through. `unused` (Android): the system does
 *  not put the app to sleep when nobody opens it for months. */
export type CrewExtraCheck = 'time_sensitive' | 'unused'
/** What no app can read: the set-up asks for it, and only the test alarm proves it. `watch`: an Apple Watch takes the alarm from
 *  a locked iPhone. The others are the maker's own list of apps that may run while nobody uses them. */
export type CrewUnknown = 'watch' | 'samsung' | 'xiaomi'

/** What the phone knows about itself. */
export interface CrewPhoneState {
  deviceId: string
  /** the station has this phone with its present push token */
  registered: boolean
  /** `true` = in order, and for what this platform does not have. A `CrewExtraCheck` is absent where it does not exist, in an
   *  older app, and while it is not known. */
  checks: Record<CrewCheck, boolean> & Partial<Record<CrewExtraCheck, boolean>>
  /** a Xiaomi phone: it has switches of its own, and the set-up names them */
  xiaomi?: boolean
  /** the same for a Samsung */
  samsung?: boolean
  /** id of the chosen sound (`sounds()`) */
  sound: string
  /** `inside` null = not known yet; the answer for ANY of the areas. `version`: the one that `setAreas` gave */
  area: { on: boolean; inside: boolean | null; version?: string | null }
  /** answers the station has not taken yet */
  waiting: number
  /** the member switched the alarms off on this phone (`setMuted`) */
  muted: boolean
  /** the end of it, in ms since 1970; null = not switched off */
  mutedUntil?: number | null
  /** the number of this build, only growing: the page compares it with the server's `min_app`. Absent in an older app */
  build?: number
}

/** An alarm as this phone received it, readable without the station. Times are ISO 8601. */
export interface CrewPhoneAlarm {
  id: string
  /** only grows; compare it, it does not start at 1 */
  rev: number
  /** `ended`: over, by the newest word this phone has */
  kind: 'alarm' | 'ended' | 'test'
  title: string
  address: string
  text: string
  /** name of the alarmed group, '' = none */
  group: string
  lat: number | null
  lng: number | null
  received_at: string
  rang: boolean
  /** absent = nothing answered on this phone */
  answer?: CrewAnswer
  /** false = given to the real alarm, whatever `kind` this phone has; absent in an older app */
  answer_test?: boolean
  /** the station does not take that answer, and nobody tries again */
  refused?: boolean
}

/** What the page showed when the member answered: the words, and whether as a test. */
export interface AnswerTo { rev: number; test: boolean }

export interface CrewPhonePlugin {
  state(): Promise<CrewPhoneState>
  /** After the sign-in and at each start: makes the key once and tells the station about this phone.
   *  Never asks the member anything. The phone also does it by itself when its push token changes. */
  register(): Promise<void>
  /** The system's question, or the settings page after a refusal. Resolves with the state after it. */
  ask(o: { what: CrewCheck | CrewExtraCheck | /** the list of a Samsung or a Xiaomi */ 'maker' }): Promise<CrewPhoneState>
  /** Everything this phone received and still keeps, newest first. */
  alarms(): Promise<{ alarms: CrewPhoneAlarm[] }>
  /** The page shows this alarm: its ring ends, and a repeat of it stays silent. ⚠️ Only from the alarm's own screen: an alarm that
   *  nobody saw must ring again. */
  opened(o: { alarmId: string }): Promise<void>
  /** Through the phone's queue, like the buttons on the lock screen, and it stops the ringing.
   *  `sent` false = kept, and tried again until the station has it, unless it `refused`. The phone
   *  stamps the answer itself, by the station's clock; an `at` counts for nothing. */
  answer(o: { alarmId: string; answer: CrewAnswer; at?: string } & Partial<AnswerTo>): Promise<{ sent: boolean; refused?: boolean }>
  sounds(): Promise<{ sounds: { id: string; name: string }[] }>
  /** At the alarm's volume, until its end or `stopSound`. Playing another one ends the first. */
  playSound(o: { id: string }): Promise<void>
  stopSound(): Promise<void>
  chooseSound(o: { id: string }): Promise<void>
  /** The member's own switch for this phone: no alarm and no push for a message; a push that still
   *  arrives does not ring, `alarms()` has it all the same. The phone keeps it and tells the station
   *  (`muted` in `PUT /api/crew/devices/{id}`). Being away never does this: such a phone rings.
   *  `until`, in ms since 1970: from then on it rings again by itself. Without it, or later than in two weeks: in two weeks. */
  setMuted(o: { muted: boolean; until?: number }): Promise<CrewPhoneState>
  /** GeoJSON, WGS84 `[lng, lat]`. null = the phone watches nothing. `version`: of the station's boundary
   *  (`home_area_version`), null or absent = the member drew the areas. */
  setAreas(o: { areas: MultiPolygon | null; version?: string | null }): Promise<void>
  /** Opens KP Front on this phone, without it `url` in the browser. Rejects when neither opens. */
  openEinsatz(o: { url: string }): Promise<void>
  /** The form of the phone's calendar for a new entry, filled in: the member saves it or not, and the app asks for no
   *  permission. Times in ms since 1970; `allDay`: both are midnight UTC of the first and of the last day. Rejects where no calendar opens. */
  addEvent(o: { title: string; place: string; notes: string; start: number; end: number; allDay: boolean }): Promise<void>
  /** Only iPhone: an alarm waits for an answer on the page, so the calendar's form and the sheet of a file close, and none
   *  opens until it has one. */
  alarmAsks(o: { asks: boolean }): Promise<void>
  /** The member is out: key, alarms, queue, areas, fences and shared files go. */
  stop(): Promise<void>
  /** An alarm arrived, changed or was tapped – also the tap that started the app: the phone keeps
   *  that one until somebody listens (`retainUntilConsumed`). */
  addListener(event: 'alarm', listener: (o: { id: string }) => void): Promise<PluginListenerHandle>
  /** Somebody tapped a message, also the tap that started the app: `page` is what it is about. */
  addListener(event: 'message', listener: (o: { page: 'events' | 'messages' }) => void): Promise<PluginListenerHandle>
  /** Answered on the lock screen, or an answer of the queue reached the station. */
  addListener(event: 'answer', listener: (o: { alarmId: string; answer: CrewAnswer; sent: boolean; refused?: boolean }) => void): Promise<PluginListenerHandle>
  /** `state()` has something new. */
  addListener(event: 'state', listener: () => void): Promise<PluginListenerHandle>
}

/** An iPhone may ring only with its ring switch on: louder needs a permission Apple gives the app, not
 *  the member. `checks.loud` false says so there, and `ask({ what: 'loud' })` can do nothing. */
export const onIphone = () => Capacitor.getPlatform() === 'ios'

const plugin = registerPlugin<CrewPhonePlugin>('CrewPhone')

/** The phone's part, or null where there is none: a browser, or an app from before it. */
export const crewPhone = (): CrewPhonePlugin | null =>
  Capacitor.isNativePlatform() && Capacitor.isPluginAvailable('CrewPhone') ? plugin : null
