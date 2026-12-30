# The server

FastAPI and Postgres. It starts with `alembic upgrade head` and one `uvicorn` process; more processes on the same
database are fine, no phone rings twice for that.

## Doors

| Door | Who | Routes |
| --- | --- | --- |
| People in | the server reads the station's files itself | `STATION_INDEX_URL` |
| Alarms in | a program with a key of `INTAKE_KEYS` | `PUT /api/intake/alarms/{number}`, `POST …/compare` |
| Consumers | a program with a key of `CONSUMER_KEYS` | `/api/station/*` |
| Members | a phone, by a personal link | `/api/crew/*` |
| Admin page | a person with the mark `admin`, by a link that works once | `/api/admin/*` |
| Push out | Google FCM, also for iPhones | `PUSH_MODE` |
| Mail out | the station's own mail service | `MAIL_URL` |
| Notices out | one POST with a line of text when an alarm did not reach everybody, or the station's files need a person | `NOTICE_URL` |

`openapi.json` has every body. `tests/test_doors.py` says who may call which route.

### An alarm

```bash
curl -X PUT https://alarm.example.org/api/intake/alarms/2041 -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" -d '{"title": "Brand klein", "address": "Beispielweg 1, Musterdorf",
  "text": "Rauch aus dem Keller", "codes": ["GROUP-1"], "kind": "alarm", "dispatched_at": "2026-01-01T03:12:00+01:00"}'
```

- `number` is the source's own number of the incident. The same number again is the same alarm, also from another
  source: further codes ring only people who did not ring yet, a better address or a pin is silent.
- 200 means stored. Send it again after anything else, with the same number. Without its database the server still
  rings from memory and answers 503.
- A code that no group has, no code, or a group without a phone rings everybody. A group in which the station rings
  nobody stays silent.
- After 100 minutes without a word the same number is a new alarm.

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
| `TRIAL` | `true`: a new person rings only once an admin switches them on. `false`: they ring by themselves | `true` |
| `MAIL_URL`, `MAIL_KEY` | gets one `POST` per mail (below) | links are shown only, and nobody hears of a silent phone |
| `PLAY_STORE_URL`, `APP_STORE_URL` | where members get the apps | no button |
| `STATION_NAME`, `LOCALE`, `LOGO_URL`, `ACCENT`, `CENTER` | what `GET /api/config` says about the station | neutral |
| `EINSATZ_URL` | where officers open the incident | no button |
| `HOME_AREA` | GeoJSON (Multi)Polygon for the automatic status | none |
| `NEXT_GROUP` | which group officers see as the next to call (`app/station/next_group.py`) | none |
| `TIME_ZONE` | for the rule above | `Europe/Zurich` |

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
it, it is a new one. So each alarm also has an `alarm_id`, which phones, answers and receipts name. Programs can ask
for the answers by the number and get those of its last alarm. An alarm keeps the mode it began with: one of a trial
never rings after the switch to `live`.

A phone that the push service did not take is tried again until the alarm is 10 minutes old.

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
| `answer_closed` | 409 | the time to answer a question is over |
| `attachment_unknown` | 404 | attachment unknown |
| `bad_invite` | 401 | the link is used or too old |
| `calendar_unknown` | 404 | the address of the calendar was replaced |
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

Orders by hand, `/api/station/dispatch` and `/api/admin/dispatch`; also `crew_sender_mode`, `invalid`, `nobody`,
`signed_out` (the admin's) and `too_long`:

| Code | Status | Meaning |
| --- | --- | --- |
| `crew_other_target` | 409 | this `external_ref` went to others |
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

## Known limits

- A server that starts while the database is down rings nobody until it is back. The source has to repeat its alarm.
- A phone can ring twice when the server dies while it sends. In doubt it rings.
- While the database is down, two servers at once (during a deploy) can show one alarm twice.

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
