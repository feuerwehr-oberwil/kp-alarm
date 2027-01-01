# The server

FastAPI and Postgres. It starts with `python -m app.migrate` and one `uvicorn` process; more processes on the same
database are fine, no phone rings twice for that.

## Doors

| Door | Who | Routes |
| --- | --- | --- |
| People in | the server reads the station's files itself | `STATION_INDEX_URL` |
| Alarms in | a program with a key of `INTAKE_KEYS` | `PUT /api/intake/alarms/{number}`, `POST …/compare`, `GET /api/intake/state` |
| Consumers | a program with a key of `CONSUMER_KEYS` | `/api/station/*` |
| Members | a phone, by a personal link | `/api/crew/*` |
| Admin page | a person with the mark `admin`, by a link that works once | `/api/admin/*` |
| Push out | Google FCM, also for iPhones | `PUSH_MODE` |
| Mail out | the station's own mail service | `MAIL_URL` |
| Watch | a GET each minute to a monitor outside, while all is well | `HEARTBEAT_URL` |
| Backup out | a nightly encrypted copy to a folder on SharePoint | `OFFSITE_BACKUP` |
| Notices out | one POST with some text when IT must look: see «Notices» | `NOTICE_URL` |

`openapi.json` has every body. `tests/test_doors.py` says who may call which route.

### An alarm

```bash
curl -X PUT https://alarm.example.org/api/intake/alarms/2041 -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" -d '{"title": "Brand klein", "address": "Beispielweg 1, Musterdorf",
  "text": "Rauch aus dem Keller", "codes": ["GROUP-1"], "kind": "alarm", "dispatched_at": "2026-01-01T03:12:00+01:00"}'
```

- `number` is the source's own number of the incident. The same number again is the same alarm, also from another
  source: further codes ring only people who did not ring yet, a better address or a pin is silent. So is another title or
  text of the source that gave the present one; another source changes neither.
- 200 means stored. Send it again after anything else, with the same number. Without its database the server still
  rings from memory and answers 503. Corrections, the end and further rings wait for the database.
- A code that no group has, no code, or a group without a phone rings everybody. A group in which the station rings
  nobody stays silent.
- After 100 minutes without a word the same number is a new alarm.
- `occurrence` (optional): the source's own id of the incident that never comes again. It is the `alarm_id`, whatever the
  number is, so two servers that hear the same source ring for one alarm. ⚠️ A source that begins to send it for an alarm
  that is open by its number rings for it again.
- `seq` (optional): a number that grows with each change the source makes. Words with a lower one than before are late:
  they change no address and no text, and their codes still ring.
- Codes of test groups only make a `test`: it rings, and the pages say that it is no real one. Any other code makes the
  same alarm a real one, and the testers ring again.
- Characters that Postgres does not take are removed.
- A message can call an alarm off: `calls_off` is the address of that alarm, written exactly as the alarm had it. When it
  is the only alarm that was ever at this address, and it is open, of the same source and with the same `codes`, no phone
  rings late or again for it. Nothing is closed, and who was not reached gets the message. What was kept back goes out when
  the alarm goes on within 10 minutes: a new address, another text, a further code, or the word of another source.
  ⚠️ In doubt it rings: another alarm at this address, also one that is over or that a source tells of later, or only some of the groups. One
  message never holds back two alarms. Any other value than a text counts as no `calls_off`, and refuses no alarm.
- `GET /api/intake/state` does nothing. 200 = the address and the key are right, and this is the `mode`: `live`, `shadow` or
  `off`. Ask it every few minutes: a wrong key then shows before the next alarm. `reason` says what this server knows to
  be wrong, `""` = nothing: `off`, `old_list` (the phones were not read for 3 minutes), `not_stored` (an alarm waits for the
  database), `no_sign_in` (no valid sign-in at Google), `no_phone` (nobody has one that rings) or `refused` (Google took
  the last alarm of the last 100 minutes, or the last silent question, for no phone). ⚠️ Only `off` takes no alarm: any other alarm reads the phones and signs in
  itself, and can ring. `phones`, `phones_read_s` and `signed_in` say what it holds while its database is away.

An officer ends an alarm that they got or ordered with `POST /api/crew/alarms/{alarm_id}/end`, an admin any alarm with
`POST /api/admin/alarms/{alarm_id}/end`. The body `{"rev"}` names the alarm as the person saw it, so a call that is sent
again never ends one that opened since. Phones that have it say so without a tone. The source's repeats and corrections do
not open it again; a further code does. An answer that comes later still counts.

### An alarm by hand

A program orders one with `POST /api/station/dispatch`, an admin with `/api/admin/dispatch`, an officer with
`/api/crew/dispatch`. `external_ref` names the order: the same one again gets the first result and rings nobody.

`available_only` (default false, of an officer or an admin only: a key always rings the whole groups) leaves out who of `group_keys` is away at that moment, by the server's own word. Whom
the order names rings all the same, and so does who never said a word. ⚠️ It is the only thing that lets «Abwesend» keep
a phone silent. `away` in the result counts the left out. When nobody with a phone is left, nothing is sent
(`nobody_available`); when the availability cannot be read, neither (`not_sent`). An order by hand never rings everybody
instead, with or without this choice.

Who ordered an alarm as an officer reads and ends it also when it did not go to them: `GET /api/crew/alarms?ordered=true`
has it too, with `mine` false.

`delivery` in an alarm by hand tells an officer how far it came: `people` it was for, `heard` = those with a phone that
confirmed it, `unreached` = no phone has it or can still get it.

### What a phone gets

The data of a push: `v`, `id`, `rev`, `k`, `ts`, `r`, and the text in `c` with its nonce `n`. AES-256-GCM with the key of
the phone; `id|rev|k|ts|r` is signed with it. `push/push_vector.json` is one, to check a decoder.

- `id` is opaque. `rev` grows with the words, and the higher one has the words to show. A ring that goes out without the
  database has a lower one than all that is stored later, so stored words and an end win. `r` is the number of the ring: a phone sounds only for a higher one than it
  knows. Calls count in tens: the first ring of a call has 1, 11, 21 … (a test that becomes real is the next call), its
  repeats +1 and +2. So `r % 10 == 1` is a new call, also for who opened the test; a repeat stays silent on a phone that
  answered or opened the alarm. A second try keeps its `r`, whatever became of the words.
- `k`: `alarm`, `test`, `message`; without a tone `update` (new words), `ended` and `check` (the phone answers with its
  checks; it has no text).
- With `IPHONE_RINGS` 2 or 3 an iPhone gets the alarm again after 35 and 70 seconds. Not when its owner answered,
  is switched off or muted, when the alarm is over, or for a test. This counts from the call that rang the phone, for ten
  minutes.
- `update` and `ended` can come to a phone that never got the alarm, when nobody knows whether it did.
- An app that did not say `proto` 2 or higher gets a push without `r`, signed as `id|rev|k|ts`, never rings again and
  hears nothing of the end.

### Quiet pushes

A Mitteilung, the reminder of a Termin and a change of one go out as `message`: no alarm sound. What a tap opens stands
as `page` in the text: `messages` or `events`. Each is a row per person in `outbox`, written together with what it
tells, and sent within some seconds by one process, to four people at a time; they wait while an alarm is on its way to
a phone. They share neither the sign-in at Google nor a connection with the alarms, and write nothing about a phone. A
restart holds them. Nobody gets one twice: when nobody knows whether Google took a push (no answer, or a 5xx), it does
not go again. Right before each push the database says whether it still holds: the person is active and rings, the phone
is theirs and not switched off by them now, the time is not over. `push` in the answers to a message says per person what became of it:
`waiting`, `sending`, `sent`, `shadow` (a trial would have sent it), `unsure`, `no_phone`, `switched_off`, `left` (the
roster), `failed`, `expired`; `null` for a quiet message. Whom the station does not ring gets none.

- **Mitteilung:** for one day. No mail goes out for it. `left` names, to the officer who writes it, who stands in the
  group and left the roster.
- **Reminder:** the day before a Termin at 18:00 (`TIME_ZONE`), until 21:00 when the server stood still. Once per `uid`,
  also when the Termin moves later. By the agenda in use when it goes out, so a held file changes nothing.
- **Change:** a Termin within 7 days whose entry says `cancelled`, or has another start or another place. One notice per
  person for a whole file, between 07:00 and 21:00, earlier only when the Termin is before that. ⚠️ An entry that is missing
  from the file is told to nobody: publish it with `cancelled: true`. Another title, text, end or list of people tells
  nothing either. A move goes to who is still invited and says what holds when it goes out, a cancellation to who was
  invited then. File and notices are stored together: when that fails, the old file stays and the next run tries again.
- After a restore nothing that waited goes out, the first file with Termine tells no change, and that day has no reminder.

### Notices

At once: codes that no group has (how many; the admin page has the words), a group without a phone that rings, nobody rung
or reached, a phone that Google refuses, an alarm that the database refuses, more
than 5 new alarms in 10 minutes from one source, key or admin (once an hour; nothing is refused), and Google not taking
our sign-in for 5 minutes. After 3 minutes: fewer than `NOTICE_BELOW_PERCENT` of the people whom the alarm should ring
confirmed it, by a phone that rang or an answer; who has no phone counts as not confirmed. And how many phones got nothing,
once per alarm, when their member heard of it on no other one; a phone that never had an address is none of them. A notice about an alarm has the
address of its page for admins, and never a name. The station's files have a notice of their own.

Between alarms, in `live` and only about people whom the station rings:

- Google takes no push for a phone: its token is dead, or the silent question of the day failed. At once, with the number
  of these phones, at most once an hour, and again after a week. Not when its member has another phone that rings. A
  question that failed goes again after an hour.
- Three phones or more did not answer the question for a day, and fewer than `NOTICE_BELOW_PERCENT` did. Again after a
  week; it is over when half of the missing answers are there.

### The station's files

`docs/station-files/` has a JSON Schema for each file the server reads, made from its own models (`just station-files`).
Whoever publishes the files tests them against these. ⚠️ A schema that takes less than before stops the files of every
station that still writes the old form: change the publisher first.

### People

The roster says who an entry is by its own id, else by another id it lists, else by the name. ⚠️ It decides for the
whole set: while one entry is not clear by that, or the roster is held for another reason or cannot be used, no person,
no group and no address changes. Everybody rings as before, and **who is new does not ring yet**. The groups and the
contacts are taken only with the roster of the same index. Termine go on; those of an unclear entry are nobody's.

The roster is `held` with the code `unclear` then, and its open entries stand in `conflicts` of
`GET /api/admin/overview`. An admin decides each with `POST /api/admin/sync` and `decision`: `same` (it is this person),
`new` (none of them) or `left` (this person left). With the last one the roster is taken with all of them together, the
other files after it. While it is still held, a new decision about the same entry replaces the one before; `conflicts`
lists all these entries, `pending` what is decided and `unclear` how many are open. 409 says why a decision cannot be taken, for example because another entry is that person already.
In a newer file the decisions hold for the entries that did not change. Who loses an id by a decision is judged like
everybody who is missing from the roster; their open links end, and so does an address that is only known by the old id.

## Settings

All from the environment. A wrong value stops the start. Lists and objects are JSON.

| Name | Meaning | Unset |
| --- | --- | --- |
| `DATABASE_URL` | Postgres | required |
| `SECRET_KEY` | at least 32 characters; another one ends every open invitation | required |
| `PUBLIC_URL` | the address people open; needed for links and mail | – |
| `WEB_DIR` | the built web part; the image sets it | API only |
| `TRUSTED_FORWARDED_HOPS` | reverse proxies in front of the server | 0 |
| `STATION_INDEX_URL`, `STATION_INDEX_TOKEN` | the station's `index.json` and its key | no files |
| `STATION_INDEX_MINUTES` | how often it is read | 60 |
| `STATION_MAX_LOST_PERCENT` | a file that takes away more waits for an admin | 20 |
| `STATION_MAX_AGE_DAYS` | an `index.json`, a roster or a groups file that is older is a fault. A file that did not change can keep its bytes when its entry in the index has a new `checked_at` (a time with a zone: the file was true then); without it its own `generated_at` counts | 3 |
| `INTAKE_KEYS` | `{"centre": "<key>"}`, at least 24 characters each | nobody |
| `CONSUMER_KEYS` | `{"wall": {"key": "<key>", "rights": ["read"]}}` | nobody |
| `PUSH_MODE` | `off`, `shadow` (decides and records, rings nobody) or `live` | `off` |
| `FCM_SERVICE_ACCOUNT` | the JSON of a Google service account | needed for `live` |
| `NOTICE_URL` | gets the notices for IT | the log only |
| `NOTICE_BELOW_PERCENT` | with fewer confirmed people IT gets a notice | 70 |
| `IPHONE_RINGS` | how often an iPhone rings while nobody answers, 1 to 3 | 1 |
| `MIN_APP_ANDROID`, `MIN_APP_IOS` | the oldest build that still works; `GET /api/config` says it as `min_app` | none |
| `TRIAL` | `true`: a new person rings only once an admin switches them on. `false`: they ring by themselves | `true` |
| `HEARTBEAT_URL` | a dead-man monitor that raises the alarm when the pings stop, with a period of 1 minute and 5 minutes of grace for a deploy. One check per server. A secret | no ping |
| `OFFSITE_BACKUP` | `{"name", "tenant_id", "client_id", "client_secret", "drive_id", "folder_id", "age_recipient"}`, see below | no copy |
| `MAIL_URL`, `MAIL_KEY` | gets one `POST` per mail (below) | links are shown only, and nobody hears of a silent phone |
| `PLAY_STORE_URL`, `APP_STORE_URL` | where members get the apps | no button |
| `STATION_NAME`, `LOCALE`, `LOGO_URL`, `ACCENT`, `CENTER` | what `GET /api/config` says about the station | neutral |
| `EINSATZ_URL` | where officers open the incident | no button |
| `OTHER_ALARM_SYSTEM` | name of another alarm system that the station still has: the form for an alarm by hand says that it does not alarm with this one | no such line |
| `PRIVACY_CONTACT`, `PRIVACY_HOSTING` | sentences of the privacy page: whom to ask, and where the server stands | left out |
| `HOME_AREA` | GeoJSON (Multi)Polygon for the automatic status | none |
| `NEXT_GROUP` | which group officers see as the next to call (`app/station/next_group.py`) | none |
| `TIME_ZONE` | the clock of the station: for the rule above, reminders and the calendar | `Europe/Zurich` |

Rights of a consumer: `read` (alarms, counts), `names` (who answered, by name), `dispatch` (ring by hand), `messages`
(write, ask, read the answers), `notices` (write only).

### Mails

`{purpose, external_ref, to, name, link}`, and by `purpose`:

| `purpose` | To | More |
| --- | --- | --- |
| `invitation` | a member: the personal link, from an admin or asked for on the page | `expires_at` |
| `admin` | an admin: the link to the admin page | `expires_at` |
| `phone_silent` | a member whose phone said nothing for 3 days; again after 14 | |
| `silent_phones` | each admin, once a week: how many phones are silent for 10 days | `count` |

A second mail with the same `external_ref` is a second try: the service drops it. `to` is always an address of the
contacts file.

In `live` each phone gets one silent question a day and answers it with its checks. Nothing that comes of it takes
anybody off a list. People whom the station does not ring get no mail about their phone.

## Alarm numbers

A source gives each alarm its own number, and can use it again for another alarm: after 100 minutes without a word on
it, it is a new one. So each alarm also has an `alarm_id`, which phones, answers and receipts name: the
`occurrence`, or one made here. Programs can ask
for the answers by the number and get those of its last alarm. An alarm keeps the mode it began with: one of a trial
never rings after the switch to `live`.

A phone that the push service did not take is tried again until its call or correction is 10 minutes old, every half minute after a
refusal (HTTP 400, 403). In this time an alarm also rings a phone that registers late: one whose address was gone, and a
new one of somebody whom the alarm called. Not when its member answered, the alarm is over or its source called it off. A repeat of the source gives no
more time; a further code that calls the same person does. A message is sent late in the same way.

An answer holds back only a ring that says nothing new. Each answer names the `rev` that the member had before them, and
whether as a `test` (`PUT /api/crew/alarms/{id}/answer`). «Gehört» for a test that is real meanwhile is refused (`alarm_is_real`), whenever it
arrives. After a new address, pin, title or text another phone of the member that never rang rings with it, although they
answered before. A phone that rang hears it without a tone, also when it had no address for some minutes. An app that
does not name them can hold back less: its member is rung once more, never less.

## Refusals

`{"detail": {"code", "message"}}`: the code is for programs, the message for people.

A phone gives up something it wants to store only after a 4xx **with** a code. Everything else it tries again, also a
4xx of a proxy, and these of the server, which have no code: 404 for an alarm or a message (its push can be faster), 409 «Bitte nochmals versuchen», 429. `DELETE /api/crew/session` answers 204 also for a session that is
over or was never there, so a phone can repeat it.

A 401 of `/api/crew/` says which end of a sign-in it is. `signed_out`: this server knows that the session was ended (the
member, an admin, the roster, 400 days without a word), and the phone deletes what it has. `session_unknown`: it never
saw it, for example after a backup was restored. Then the phone keeps its key and what waits, goes on ringing and
asks for a new sign-in; the session opens nothing either way.

Phones, `/api/crew/`:

| Code | Status | Meaning |
| --- | --- | --- |
| `absence_over` | 422 | the absence is over already |
| `absence_unknown` | 404 | no absence of this member |
| `alarm_is_real` | 409 | «Gehört» for the test that this alarm was: the member has to answer the real one |
| `alarm_reopened` | 409 | a further group opened the alarm again after the `rev` that this end names; it goes on |
| `answer_closed` | 409 | the time to answer a question is over |
| `attachment_unknown` | 404 | attachment unknown |
| `bad_invite` | 401 | the link is used or too old |
| `calendar_exists` | 409 | there is an address already, and this call replaces none |
| `calendar_unknown` | 404 | the address of the calendar was replaced |
| `event_unknown` | 404 | no Termin of this member |
| `invalid` | 422 | `errors` says where |
| `no_home_area` | 404 | the station has none |
| `no_mail` | 503 | the station sends no mails |
| `nobody` | 422 | nobody would get it |
| `not_a_choice` | 422 | the question has no such answer |
| `officers_only` | 403 | officers only |
| `phone_muted` | 409 | the member switched its alarms off |
| `phone_not_registered` | 409 | it has no push token yet |
| `phone_of_another` | 409 | somebody else is signed in on it |
| `phone_unknown` | 404 | no phone of this member |
| `session_unknown` | 401 | this server does not know the sign-in |
| `signed_out` | 401 | the sign-in is over |
| `too_long` | 413 | too long |
| `too_many_absences` | 409 | too many absences |
| `too_many_phones` | 409 | too many phones |
| `unknown_group` | 422 | unknown group |
| `crew_sender_mode` | 409 | sending has another mode than `expected_mode`; `mode` is the one of now |

Orders by hand, `/api/station/dispatch`, `/api/admin/dispatch` and `/api/crew/dispatch`; also `crew_sender_mode`,
`invalid`, `nobody`, `officers_only`, `signed_out` (not of a program) and `too_long`:

| Code | Status | Meaning |
| --- | --- | --- |
| `crew_other_target` | 409 | this `external_ref` went to others, or with another `available_only` |
| `nobody_available` | 409 | `available_only`, and of these groups nobody with a phone is available; nothing was sent |
| `unknown_target` | 422 | a group or person is unknown |
| `not_sent` | 503 | the database failed; it has no order with this `external_ref`, and nothing was sent |
| `sending_off` | 503 | sending is switched off, and there is no order with this `external_ref` |
| `unknown` | 503 | it may have gone out: the same `external_ref` again says it, or sends it, and rings nobody twice |
| `key_wrong` | 401 | key wrong |
| `no_consumer` | 403 | `CONSUMER_KEYS` is empty |
| `right_missing` | 403 | the key lacks the right |

## Running it

One image, one process: phones ring from its memory while the database is down, so start no second worker. The image
runs the migrations and then the server. `GET /api/health` answers 200 only when this process can take an alarm; with
`PUSH_MODE=live` Google must have taken the account. It stays 200 (`"memory"`) when the database goes away later, so
that a host does not restart the one process that can still ring. `railway.json` sets that check and lets the old
process run until the new one is healthy.

A version starts also on tables that a newer one made, without migrating, and says so in the log. So a release can be
taken back, and the old process can restart during a deploy. Any other fault of a migration stops the start. Servers
that start at the same time migrate one after the other.

What a ping to `HEARTBEAT_URL` says depends on `PUSH_MODE`:

- `live`: sign-in and phones are ready. The phones were read within three minutes (the loop of sending runs), no alarm waits to
  be stored, the database takes a write, Google signs the server in, and somebody has a phone that rings.
  Whether Google takes a push shows only when one is sent; one that it refuses makes a notice.
- `shadow`: the server records alarms. The same without Google and the phones, and only while `TRIAL` is true: after the
  trial a server that only records is a fault.
- `off`: no ping.

[docs/run-book.md](../docs/run-book.md) says what to do when something is wrong.

## The nightly copy

Between 1 and 5 o'clock (`TIME_ZONE`) the server dumps the database, encrypts it with [age](https://age-encryption.org)
and puts one file into the folder. Every copy of the last 30 days stays, and the first one of each month for a year.
When it does not work for two nights, or never did, `NOTICE_URL` hears of it.

`name` is this server's own in the folder (`a-z`, `0-9`, `-`): it is part of each file name, and the server removes only
copies with its own. Two servers never have the same one.

1. `age-keygen -o key.txt` on your own computer. The public key goes into `age_recipient`. Keep `key.txt` in two places
   outside the server: without it no copy can be read.
2. A folder on SharePoint, and an app registration in Microsoft Entra that may write into this one folder only. Its
   secret runs out: note the date.
3. Set `OFFSITE_BACKUP`, wait a night, and prove the copy ([run book](../docs/run-book.md#restore)).

## Known limits

- During the first deploy of this version the old process still runs for up to 30 seconds and drops the new fields of open
  alarms. Deploy it while no alarm is open.
- A server that starts while the database is down rings nobody until it is back. The source has to repeat its alarm.
- A server that starts while the database answers only now and then can know the phones and not the open alarm. A repeat of
  that alarm is then a new one, and the phones ring twice.
- An older app names no `rev` with an answer, so only the time of the press says whether it was for the test. «Gehört» in the
  moment when the alarm turns real can stand as «Ich komme» then. It holds back no ring.
- An app from before `r` can ring twice when the server dies while it sends. In doubt it rings.
- When a process is killed, another one takes up what it had to send within about 15 seconds.
- Without the database only first rings go out. The alarm is decided again when that is back, by what other processes
  stored since. A ring that does not fit that call does not count for it, so the phone can ring twice.
- While one of two servers (during a deploy) has no database, an alarm that is known only by its `number` can become two,
  and both stay. Let the source send an `occurrence`.

## `app/sending` in another program

The folder runs without the rest of the server: it imports nothing else of it and reads no setting. Give `Sender` a
`Station` (`store.py`). What changed for such a program:

- **`Copy`:** new `revs` (each revision that phones can have, for receipts) and `failed` (it rang and the database refused
  it: `keep` gets it with no words, and must not write over what it has).
- **Tables:** `send_pushes` has three more columns, `r`, `phone` and `unsure`; migration `0004` has them. The tables stand on
  `app.sending.base.Base`.
- **`Station`:** `rang` returns person to the newest `r` they confirmed, no longer a set; who answered counts too.
  `tell(text, alarm_id="")` gets the alarm. `directory` can say in `answered` who has answered, and the `rev` that they had before them (0 = not known), else an
  iPhone rings again for them too; and in `refused` the phones that Google took nothing for.
- **`Device`:** `checks` (only kept) and `proto`. ⚠️ Pass the `proto` of the phone: below 2 it gets a push without `r`, no
  `ended`, and never rings again.
- **`Sender`:** `iphone_rings=1`, `notice_below=70`; `intake(…, occurrence, seq, calls_off)`, `dispatch(…, by)`, and new `end` (with
  the `rev` that the person saw) and `send_check`.
- **Ids:** opaque. The one of a message ends in `~news`, no longer begins with `news-`. Give `occurrence` to ring for the
  same alarm as another server.
- **State:** a process keeps the fields of an open alarm that it does not know, so a newer one can run beside it. ⚠️ A
  version from before this one drops them.

## The first admin

```bash
python -m app.admin "Muster Anna"   # a name on the roster, or an id
```

prints a link that works once, for 15 minutes, and ends every older sign-in of this person to the admin page.

## What is stored about one person

```bash
python -m app.person show "Muster Anna"     # everything, as JSON
python -m app.person forget "Muster Anna"   # deletes it; only for who left the roster
```

Who leaves the roster is signed out at once and loses the mark `admin`, their status and their absences. 400 days later
the person is deleted, with their answers and receipts.
