import type { Words } from '../de/words'

export const words: Words = {
  ok: 'OK',
  cancel: 'Annuler',
  close: 'Fermer',
  clear: 'Effacer',
  clearSearch: 'Effacer la recherche',
  retry: 'Réessayer',
  broken: 'Le chargement a échoué',
  on: 'Activé',
  off: 'Désactivé',
  offline: {
    title: 'Serveur injoignable',
    hint: 'Cela ne marche pas sans réseau.',
  },
  slow: {
    title: 'Le démarrage prend plus de temps que d’habitude',
    hint: 'Vérifie le réseau et réessaie.',
    reload: 'Redémarrer',
  },
  map: {
    title: 'Carte',
    sources: 'Afficher les sources de la carte',
    zoomIn: 'Agrandir',
    zoomOut: 'Réduire',
    north: 'Orienter au nord',
  },
  errors: {
    unreachable: 'Serveur injoignable',
    timeout: 'Pas de réponse',
    unexpected: 'Réponse inattendue – réessayer',
    signedOut: 'Session expirée',
    forbidden: 'Pas autorisé',
    notFound: 'Introuvable',
    tooMany: 'Trop de tentatives',
    busy: 'Pas de réponse',
    fault: 'Erreur de traitement',
    rejected: 'Requête refusée',
  },
}
