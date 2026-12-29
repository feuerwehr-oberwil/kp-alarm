// The few words of the shared parts: buttons, dialogs, the time wheel, errors.
export const words = {
  ok: 'OK',
  cancel: 'Abbrechen',
  close: 'Schliessen',
  clear: 'Leeren',
  clearSearch: 'Suche leeren',
  retry: 'Erneut versuchen',
  on: 'An',
  off: 'Aus',
  timeOfDay: '{time} Uhr',
  offline: {
    title: 'Server nicht erreichbar',
    hint: 'Ohne Netz geht das nicht.',
  },
  slow: {
    title: 'Start dauert länger als gewöhnlich',
    hint: 'Prüfe das Netz und versuche es noch einmal.',
    reload: 'Neu starten',
  },
  wheel: {
    invalidTime: 'Zeit als HH:MM, z. B. 23:53',
    skippedTime: 'Diese Uhrzeit gibt es wegen der Zeitumstellung nicht – bitte 03:00 oder später wählen.',
    day: 'Tag',
    hour: 'Stunde',
    minute: 'Minute',
    now: 'Jetzt',
    ok: 'OK',
  },
  map: {
    title: 'Karte',
    sources: 'Kartenquellen anzeigen',
    zoomIn: 'Vergrössern',
    zoomOut: 'Verkleinern',
    north: 'Nach Norden ausrichten',
  },
  errors: {
    unreachable: 'Server nicht erreichbar',
    timeout: 'Keine Antwort',
    unexpected: 'Unerwartete Antwort – erneut versuchen',
    signedOut: 'Anmeldung abgelaufen',
    forbidden: 'Keine Berechtigung',
    notFound: 'Nicht gefunden',
    tooMany: 'Zu viele Versuche',
    busy: 'Keine Antwort',
    fault: 'Fehler bei der Verarbeitung',
    rejected: 'Anfrage abgelehnt',
  },
}

export type Words = typeof words
