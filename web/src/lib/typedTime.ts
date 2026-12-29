/** Hours need two digits – «0930», never «930». Before that, «930», «9.05» and «1124» were read as times by
 * themselves. */

/**
 * What the field shows after a keystroke: the digits as HH:MM, the colon put in after the second
 * digit. «2» «3» → «23:», «5» «3» → «23:53»; a pasted «2353» or «23.53» → «23:53». Backspace over
 * the colon takes the hour's last digit with it («23:» → «2»), else the colon would come straight back.
 */
export function autoColon(prev: string, raw: string): string {
  let digits = raw.replace(/\D/g, '').slice(0, 4)
  if (raw.length < prev.length && prev.endsWith(':') && !raw.includes(':')) digits = digits.slice(0, -1)
  return digits.length < 2 ? digits : `${digits.slice(0, 2)}:${digits.slice(2)}`
}

/** '23:53' → [h, mi]; null while it is still being typed («23:5») or out of range («24:00», «23:60»). */
export function parseTypedTime(raw: string): [h: number, mi: number] | null {
  const m = /^(\d{2}):(\d{2})$/.exec(raw.trim())
  if (!m) return null
  const h = Number(m[1])
  const mi = Number(m[2])
  return h <= 23 && mi <= 59 ? [h, mi] : null
}
