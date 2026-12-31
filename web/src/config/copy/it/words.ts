import type { Words } from '../de/words'

export const words: Words = {
  ok: 'OK',
  cancel: 'Annulla',
  close: 'Chiudi',
  clear: 'Svuota',
  clearSearch: 'Svuota la ricerca',
  retry: 'Riprova',
  broken: 'Caricamento non riuscito',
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
