/** The browser's locks for a test, one queue per name: jsdom has none. */
export function fakeLocks() {
  const last = new Map<string, Promise<unknown>>()
  return {
    request: (name: string, run: () => Promise<unknown>) => {
      const turn = (last.get(name) ?? Promise.resolve()).then(run)
      last.set(name, turn.catch(() => undefined))
      return turn
    },
  }
}
