import type { Words } from '../de/words'

export const words: Words = {
  ok: 'OK',
  cancel: 'Annulla',
  close: 'Chiudi',
  clear: 'Svuota',
  clearSearch: 'Svuota la ricerca',
  retry: 'Riprova',
  on: 'Attivo',
  off: 'Spento',
  offline: {
    title: 'Server non raggiungibile',
    hint: 'Senza rete non funziona.',
  },
  slow: {
    title: 'L’avvio richiede più tempo del solito',
    hint: 'Controlla la rete e riprova.',
    reload: 'Riavvia',
  },
  wheel: {
    invalidTime: 'Ora nel formato HH:MM, ad es. 23:53',
    skippedTime: 'Quest\'ora non esiste (cambio dell\'ora) – scegliere le 03:00 o più tardi.',
    day: 'Giorno',
    hour: 'Ora',
    minute: 'Minuto',
    now: 'Adesso',
    ok: 'OK',
  },
  map: {
    title: 'Mappa',
    sources: 'Mostra le fonti della mappa',
    zoomIn: 'Ingrandisci',
    zoomOut: 'Riduci',
    north: 'Orienta a nord',
  },
  errors: {
    unreachable: 'Server non raggiungibile',
    timeout: 'Nessuna risposta',
    unexpected: 'Risposta inattesa – riprovare',
    signedOut: 'Sessione scaduta',
    forbidden: 'Non autorizzato',
    notFound: 'Non trovato',
    tooMany: 'Troppi tentativi',
    busy: 'Nessuna risposta',
    fault: 'Errore di elaborazione',
    rejected: 'Richiesta rifiutata',
  },
}
