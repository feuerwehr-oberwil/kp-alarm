import { Directory, Filesystem } from '@capacitor/filesystem'
import { Share } from '@capacitor/share'

const base64 = (blob: Blob) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
  reader.onerror = () => reject(reader.error ?? new Error('unreadable'))
  reader.readAsDataURL(blob)
})

export async function share(blob: Blob, name: string): Promise<void> {
  const path = name.replace(/[/\\:]/g, '_')
  const { uri } = await Filesystem.writeFile({ path, data: await base64(blob), directory: Directory.Cache })
  // a closed sheet rejects too, and is no failure
  await Share.share({ files: [uri] }).catch(() => undefined)
}
