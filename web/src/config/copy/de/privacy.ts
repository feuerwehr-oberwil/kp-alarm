import { brand } from '../../brand'
import { crewCopy } from './crew'

/** What the app and its server keep, and who sees it. German only: this text counts. `{station}` = the brigade; `{hosting}` and `{contact}` = its own
 *  sentences (PRIVACY_HOSTING, PRIVACY_CONTACT). */
export const privacy = {
  title: 'Datenschutz',
  contact: 'Wende dich dafür an deine Feuerwehr.',
  intro: `${brand.name} alarmiert die Mitglieder von {station} auf ihrem Telefon. Verantwortlich für die Daten ist {station}.`,
  parts: [
    { title: 'Was gespeichert wird', lines: [
      'Aus den Listen der Feuerwehr: Name, Grad, Gruppen, Mailadresse und deine Kennungen in anderen Systemen der Feuerwehr.',
      'Deine Termine, auch die Zeile, die nur für dich gilt, zum Beispiel deine Aufgabe.',
      'Von deinem Telefon: das Modell, zum Beispiel «Samsung SM-S911B», damit ein verlorenes Telefon vom neuen zu unterscheiden ist. Dazu, was du der App erlaubt hast, ob es klingeln kann, die Version der App, wann es sich zuletzt gemeldet hat und eine Kennung für den Versand der Alarme.',
      'Zu jedem Alarm: ob er bei dir angekommen ist, ob das Telefon geklingelt hat, deine Antwort und ihre Zeit. Beim iPhone heisst «geklingelt», dass die Meldung mit Ton an das iPhone übergeben wurde. Hat die Feuerwehr noch ein anderes Alarmsystem: auch, ob es dich alarmiert hat.',
      'Ob du verfügbar bist und seit wann, deine Abwesenheiten, ob du eine Mitteilung gelesen hast und deine Antwort darauf.',
    ] },
    { title: 'Dein Standort', lines: [
      crewCopy.crew.setup.steps.location.why,
      'Das Telefon prüft ihn nur, wenn du «Von selbst verfügbar» einschaltest. Es rechnet selbst, ob du in deinem Gebiet bist, und meldet der Feuerwehr «im Gebiet» oder «ausserhalb» und die Zeit dazu.',
      'Ein eigenes Gebiet, das du zeichnest, bleibt auf dem Telefon.',
    ] },
    { title: 'Wer es sieht', lines: [
      'Alle Mitglieder sehen bei einem Alarm, den sie bekommen, wie viele Personen kommen.',
      'Offiziere sehen auch die Namen, wer verfügbar oder abwesend ist und seit wann, und wen sie alarmieren können. Die Verwaltung sieht, wer kommt, wer abwesend ist und wessen Telefon klingelt.',
      'Wer einen Alarm von Hand auslöst, kann ihn auf die Verfügbaren beschränken. Dann klingelt dein Telefon nicht, wenn du abwesend bist.',
      'Wer eine Frage stellt, sieht, wer was geantwortet hat.',
      'Programme der Feuerwehr, zum Beispiel ein Bildschirm im Magazin, sehen es nur, wenn die Feuerwehr es ihnen erlaubt.',
      'Erstellst du eine Kalenderadresse, sieht jeder deine Termine, der sie hat, auch ohne Anmeldung. Sie gilt auch nach dem Abmelden, bis du sie abschaltest, eine neue erstellst oder die Feuerwehr dein Telefon abmeldet.',
    ] },
    { title: 'Andere Dienste', lines: [
      'Alarme und Mitteilungen gehen über den Dienst von Google auf das Telefon, beim iPhone auch über Apple. Titel, Adresse und Text sind verschlüsselt. Beide sehen, an welches Telefon etwas geht, welcher Art es ist, zum Beispiel Alarm, Test oder Mitteilung, eine Nummer und die Zeit. Beim iPhone steht das auch in Worten dabei, zum Beispiel «Alarm – Feuerwehr».',
      'Verschickt die Feuerwehr Links zum Anmelden per Mail, bekommt ihr Mailversand deinen Namen, deine Mailadresse und den Link.',
      'Die Karten kommen vom Bundesamt für Landestopografie (swisstopo). Es sieht dabei die Internetadresse deines Geräts und den Ausschnitt der Karte.',
      '{hosting}',
      'Es gibt keine Werbung, keine Auswertung deines Verhaltens und keinen Verkauf von Daten.',
    ] },
    { title: 'Wie lange', lines: [
      'Der Server löscht Alarme, Antworten und Mitteilungen nach 400 Tagen. Ist eine Abwesenheit vorbei, löscht er sie beim nächsten Aufräumen, in der Regel innert einer Stunde.',
      'Verschlüsselte Sicherungskopien bleiben bis zu einem Jahr bestehen. Auch wer gelöscht ist, steht so lange noch darin.',
      'Wenn du dich abmeldest, löscht die App alles auf dem Telefon, und es klingelt nicht mehr.',
      'Wer nicht mehr auf der Personalliste steht, ist abgemeldet. Der Server löscht Status und Abwesenheiten sofort, die Person und ihre Antworten nach 400 Tagen. Was in den Listen der Feuerwehr steht, löscht die Feuerwehr dort.',
    ] },
    { title: 'Deine Rechte', lines: [
      'Du kannst verlangen, dass dir {station} deine Daten zeigt, sie berichtigt oder löscht. {contact}',
    ] },
  ],
}
