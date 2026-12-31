import type { Words } from '../de/words'

export const words: Words = {
  ok: 'OK',
  cancel: 'Cancel',
  close: 'Close',
  clear: 'Clear',
  clearSearch: 'Clear search',
  retry: 'Try again',
  broken: 'This could not be loaded',
  on: 'On',
  off: 'Off',
  offline: {
    title: 'Server unreachable',
    hint: 'This does not work without a network.',
  },
  slow: {
    title: 'Startup is taking longer than usual',
    hint: 'Check the network and try again.',
    reload: 'Restart',
  },
  map: {
    title: 'Map',
    sources: 'Show map sources',
    zoomIn: 'Zoom in',
    zoomOut: 'Zoom out',
    north: 'Align north',
  },
  errors: {
    unreachable: 'Server unreachable',
    timeout: 'No answer',
    unexpected: 'Unexpected answer – try again',
    signedOut: 'Sign-in expired',
    forbidden: 'Not permitted',
    notFound: 'Not found',
    tooMany: 'Too many attempts',
    busy: 'No answer',
    fault: 'Error while processing',
    rejected: 'Request rejected',
  },
}
