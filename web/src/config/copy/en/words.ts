import type { Words } from '../de/words'

export const words: Words = {
  ok: 'OK',
  cancel: 'Cancel',
  close: 'Close',
  clear: 'Clear',
  clearSearch: 'Clear search',
  retry: 'Try again',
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
  wheel: {
    invalidTime: 'Time as HH:MM, e.g. 23:53',
    skippedTime: 'This time does not exist (clocks go forward) – pick 03:00 or later.',
    day: 'Day',
    hour: 'Hour',
    minute: 'Minute',
    now: 'Now',
    ok: 'OK',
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
