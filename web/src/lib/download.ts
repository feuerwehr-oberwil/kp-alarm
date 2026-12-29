import { Capacitor } from '@capacitor/core'

/** Hands a file to the member: a browser saves it, a phone app shows the system's sheet (open, save, send). */
export async function handOver(blob: Blob, name: string): Promise<void> {
  if (Capacitor.isNativePlatform()) return (await import('./native/share')).share(blob, name)
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  a.click()
  // some browsers start to read it only after the click
  setTimeout(() => URL.revokeObjectURL(url), 5_000)
}
