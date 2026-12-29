// The texts of the admin page: German, or the station's language as a chunk over it.
import { language, overlay, type Localizable } from '../config/copy'
import { admin as german, type AdminTexts } from '../config/copy/de/admin'

const LANGUAGES: Record<string, () => Promise<{ admin: Localizable<AdminTexts> }>> = {
  en: () => import('../config/copy/en/admin'),
  fr: () => import('../config/copy/fr/admin'),
  it: () => import('../config/copy/it/admin'),
}
let shown: AdminTexts = german

/** Before the first render. Its chunk not there: German. */
export async function loadAdminText(): Promise<void> {
  const other = await LANGUAGES[language()]?.().catch(() => null)
  if (other) shown = overlay(german, other.admin)
}
export const adminText = () => shown
