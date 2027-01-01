// A stand-in for the phone's part (lib/native/crewPhone): the tests and the dev server run the
// member's part as on a phone, without one. On the dev server: `/?phone`. No build ships it.
import type { CrewCheck, CrewExtraCheck, CrewPhoneAlarm, CrewPhoneState } from '../lib/native/crewPhone'

export interface StandIn { state?: Partial<CrewPhoneState>; alarms?: CrewPhoneAlarm[]; ios?: boolean; /** the app's own part beside it (native/station); url null = no station yet */ station?: { url: string | null; name: string | null } }

/** ⚠️ Self-contained: Playwright sends its source into the page (`addInitScript`). */
export function installCrewPhone({ state: given, alarms: received, ios, station }: StandIn = {}) {
  const w = window as unknown as Record<string, unknown>
  const listeners: { id: string; event: string; call: (data: unknown) => void }[] = []
  let alarms = received ?? []
  let state: CrewPhoneState = {
    deviceId: 'stand-in-phone', registered: true, sound: 'pager', area: { on: true, inside: true }, waiting: 0, muted: false,
    checks: { notifications: true, loud: true, battery: true, location: true }, ...given,
  }
  const tell = (event: string, data: unknown) => { for (const l of listeners) if (l.event === event) l.call(data) }
  const sounds = [['pager', 'Pager'], ['siren', 'Sirene'], ['horn', 'Horn'], ['bell', 'Glocke'], ['pulse', 'Puls']].map(([id, name]) => ({ id, name }))
  const methods: Record<string, (o: Record<string, unknown>) => unknown> = {
    state: () => state,
    register: () => { state = { ...state, registered: true }; tell('state', {}) },
    ask: ({ what }) => { state = { ...state, checks: { ...state.checks, [what as CrewCheck | CrewExtraCheck]: true } }; return state },
    alarms: () => ({ alarms }),
    opened: () => undefined,
    answer: async (o) => {
      alarms = alarms.map((a) => (a.id === o.alarmId ? { ...a, answer: o.answer as CrewPhoneAlarm['answer'] } : a))
      const sent = await fetch(`/api/crew/alarms/${String(o.alarmId)}/answer`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ answer: o.answer, at: new Date().toISOString(), rev: o.rev, test: o.test }),
      }).then((r) => r.ok, () => false)
      state = { ...state, waiting: sent ? 0 : 1 }
      return { sent }
    },
    sounds: () => ({ sounds }),
    playSound: () => undefined, stopSound: () => undefined,
    chooseSound: ({ id }) => { state = { ...state, sound: id as string } },
    setMuted: ({ muted, until }) => { state = { ...state, muted: !!muted, mutedUntil: muted ? Number(until) : null }; return state },
    setAreas: ({ areas, version }) => { state = { ...state, area: { on: !!areas, inside: areas ? true : null, version: (version ?? null) as string | null } } },
    openEinsatz: ({ url }) => { window.open(url as string) },
    alarmAsks: () => undefined,
    addEvent: (o) => { console.info('calendar', o) },
    stop: () => { alarms = [] },
  }
  const door: typeof methods = {
    current: () => station,
    choose: ({ url, take, path }) => { if (take) location.assign(path as string); return { ok: true, url, name: 'Feuerwehr Musterdorf' } },
    leave: () => location.assign('/'),
  }
  // the bridge as the native shell brings it (@capacitor/core): `alarm` in the console rings one
  if (ios) w.webkit = { messageHandlers: { bridge: {} } }
  else w.androidBridge = {}
  w.Capacitor = Object.assign(w.Capacitor ?? {}, {
    PluginHeaders: [{ name: 'CrewPhone', methods: [
      ...Object.keys(methods).map((name) => ({ name, rtype: 'promise' })), { name: 'addListener', rtype: 'callback' }, { name: 'removeListener' },
    ] }, ...(station ? [{ name: 'Station', methods: Object.keys(door).map((name) => ({ name, rtype: 'promise' })) }] : [])],
    nativePromise: async (_plugin: string, method: string, o: Record<string, unknown>) => structuredClone(await { ...methods, ...door }[method](o ?? {})),
    nativeCallback: (_plugin: string, _method: string, o: { eventName: string }, call: (data: unknown) => void) => {
      const id = String(listeners.length)
      listeners.push({ id, event: o.eventName, call })
      return id
    },
  })
  w.crewAlarm = (alarm: CrewPhoneAlarm) => { alarms = [alarm, ...alarms.filter((a) => a.id !== alarm.id)]; tell('alarm', { id: alarm.id }) }
}
