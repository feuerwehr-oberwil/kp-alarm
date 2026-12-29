// What a typed name finds. Umlauts match both ways («Mueller» = «Müller»), accents and case do not count, and
// from four letters on one typo at the start of a word is forgiven.

const fold = (s: string) =>
  s.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss').normalize('NFD').replace(/[\u0300-\u036f]/g, '')

const MIN_TYPO_LEN = 4

/** Equal, or one letter wrong, missing, added or swapped with its neighbour. */
function withinOneEdit(a: string, b: string): boolean {
  let i = 0
  while (i < a.length && i < b.length && a[i] === b[i]) i++
  if (a.length === b.length) return a.slice(i + 1) === b.slice(i + 1) || (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2))
  const [long, short] = a.length > b.length ? [a, b] : [b, a]
  return long.length - short.length === 1 && long.slice(i + 1) === short.slice(i)
}

/** A test for many names against one typed text; nothing typed finds everybody. */
export function finder(typed: string): (name: string) => boolean {
  const term = fold(typed.trim())
  return (name) => {
    const text = fold(name)
    if (text.includes(term)) return true
    if (term.length < MIN_TYPO_LEN || /\s/.test(term)) return false
    return text.split(/[^a-z0-9]+/).some((word) => word && [-1, 0, 1].some((d) => withinOneEdit(term, word.slice(0, term.length + d))))
  }
}
