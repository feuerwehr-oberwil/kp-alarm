import { brand } from '../../brand'

/** What the app and its server keep, and who sees it. German only: this text counts. `{station}` = the brigade. */
export const privacy = {
  title: 'Datenschutz',
  intro: `${brand.name} alarmiert die Mitglieder von {station} auf ihrem Telefon. Verantwortlich für die Daten ist {station}. Gespeichert sind sie auf dem Server der Feuerwehr.`,
  parts: [
    { title: 'Was gespeichert wird', lines: [
      'Aus der Personalliste der Feuerwehr: Name, Grad, Gruppen und Mailadresse.',
      'Von deinem Telefon: ob es klingeln kann, die Version der App, wann es sich zuletzt gemeldet hat und eine Kennung für den Versand der Alarme.',
      'Zu jedem Alarm: ob er bei dir angekommen ist, ob das Telefon geklingelt hat und deine Antwort.',
      'Ob du verfügbar bist, deine Abwesenheiten und deine Antworten auf Mitteilungen.',
    ] },
    { title: 'Dein Standort', lines: [
      'Dein Standort verlässt das Telefon nie. Wenn du «Verfügbar» automatisch setzen lässt, prüft das Telefon selbst, ob du in deinem Gebiet bist, und meldet nur «drinnen» oder «draussen».',
      'Ein eigenes Gebiet, das du zeichnest, bleibt auf dem Telefon.',
    ] },
    { title: 'Wer es sieht', lines: [
      'Alle Mitglieder sehen, wie viele Personen verfügbar sind und wie viele kommen.',
      'Offiziere und die Verwaltung sehen auch die Namen.',
      'Programme der Feuerwehr, zum Beispiel ein Bildschirm im Magazin, sehen es nur, wenn die Feuerwehr es ihnen erlaubt.',
    ] },
    { title: 'Andere Dienste', lines: [
      'Alarme und Mitteilungen gehen über den Dienst von Google auf das Telefon, beim iPhone auch über Apple. Der Inhalt ist verschlüsselt: Beide sehen nur, dass etwas an dieses Telefon geht.',
      'Die Karten kommen vom Bundesamt für Landestopografie (swisstopo). Es sieht dabei die Internetadresse deines Geräts und den Ausschnitt der Karte.',
      'Es gibt keine Werbung, keine Auswertung deines Verhaltens und keinen Verkauf von Daten.',
    ] },
    { title: 'Wie lange', lines: [
      'Alarme, Antworten und Mitteilungen werden nach 400 Tagen gelöscht, eine Abwesenheit, sobald sie vorbei ist.',
      'Wenn du dich abmeldest, löscht die App alles auf dem Telefon, und es klingelt nicht mehr.',
      'Wer nicht mehr auf der Personalliste steht, ist abgemeldet.',
    ] },
    { title: 'Deine Rechte', lines: [
      'Du kannst verlangen, dass dir {station} deine Daten zeigt, sie berichtigt oder löscht. Wende dich dafür an deine Feuerwehr.',
    ] },
  ],
}
