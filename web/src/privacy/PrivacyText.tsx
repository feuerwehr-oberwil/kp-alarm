import { privacy } from '../config/copy/de/privacy'
import { fillTemplate } from '../lib/format'
import { station } from '../lib/station'
import s from './Privacy.module.css'

/** What is kept, and who sees it. In a sheet of the settings, and as a page of its own for the app stores. */
export default function PrivacyText() {
  const say = (text: string) => fillTemplate(text, { station: station().name })
  return (
    <div className={s.text} lang="de">
      <p>{say(privacy.intro)}</p>
      {privacy.parts.map(({ title, lines }) => (
        <section key={title}><h2>{title}</h2><ul>{lines.map((line) => <li key={line}>{say(line)}</li>)}</ul></section>
      ))}
    </div>
  )
}
