// A personal link that «In der App anmelden» in the browser hands to this app (../crew/start · appLink).
import { linkFromBrowser } from './station'

/** Hands every such link to `take`: the one that started the app, and those that come later. Each comes once. ⚠️ Any page
 *  or app can send one, so it only opens the door: who signs in taps there. */
export function onOpenLink(take: (link: string) => void): () => void {
  let over = false
  const look = async () => {
    const { link } = await linkFromBrowser.take()
    if (link && !over) take(link)
  }
  const heard = linkFromBrowser.listen(() => void look())
  void look()
  return () => { over = true; void heard.then((h) => h.remove()) }
}
