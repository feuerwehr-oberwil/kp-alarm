# The server

FastAPI and Postgres. It starts with `python -m app.migrate` and one `uvicorn` process; more processes on the same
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
| Watch | a GET each minute to a monitor outside, while all is well | `HEARTBEAT_URL` |
| Backup out | a nightly encrypted copy to a folder on SharePoint | `OFFSITE_BACKUP` |
| Notices out | one POST with a line of text when an alarm did not reach everybody | `NOTICE_URL` |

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
| `INTAKE_KEYS` | `{"centre": "<key>"}`, at least 24 characters each | nobody |
| `CONSUMER_KEYS` | `{"wall": {"key": "<key>", "rights": ["read"]}}` | nobody |
| `PUSH_MODE` | `off`, `shadow` (decides and records, rings nobody) or `live` | `off` |
| `FCM_SERVICE_ACCOUNT` | the JSON of a Google service account | needed for `live` |
| `NOTICE_URL` | gets the notices for IT | the log only |
| `HEARTBEAT_URL` | a dead-man monitor that raises the alarm when the pings stop, with a period of 1 minute and 5 minutes of grace for a deploy. One check per server. A secret | no ping |
| `OFFSITE_BACKUP` | `{"name", "tenant_id", "client_id", "client_secret", "drive_id", "folder_id", "age_recipient"}`, see below | no copy |
| `MAIL_URL`, `MAIL_KEY` | gets `{purpose, external_ref, to, name, link, expires_at}` per mail; `purpose` is `invitation` or `admin` | links are shown only |
| `PLAY_STORE_URL`, `APP_STORE_URL` | where members get the apps | no button |
| `STATION_NAME`, `LOCALE`, `LOGO_URL`, `ACCENT`, `CENTER` | what `GET /api/config` says about the station | neutral |
| `EINSATZ_URL` | where officers open the incident | no button |
| `PRIVACY_CONTACT`, `PRIVACY_HOSTING` | sentences of the privacy page: whom to ask, and where the server stands | left out |
| `HOME_AREA` | GeoJSON (Multi)Polygon for the automatic status | none |
| `NEXT_GROUP` | which group officers see as the next to call (`app/station/next_group.py`) | none |
| `TIME_ZONE` | for the rule above | `Europe/Zurich` |

Rights of a consumer: `read` (alarms, counts), `names` (who answered, by name), `dispatch` (ring by hand), `messages`
(write, ask, read the answers), `notices` (write only).

## Alarm numbers

A source gives each alarm its own number, and can use it again for another alarm: after 100 minutes without a word on
it, it is a new one. So each alarm also has an `alarm_id`, which phones, answers and receipts name. Programs can ask
for the answers by the number and get those of its last alarm. An alarm keeps the mode it began with: one of a trial
never rings after the switch to `live`.

A phone that the push service did not take is tried again until the alarm is 10 minutes old.

## Refusals

`{"detail": {"code", "message"}}`: the code is for programs, the message for people.

A phone gives up something it wants to store only after a 4xx **with** a code. Everything else it tries again, also a
4xx of a proxy, and these of the server, which have no code: 401 (signed out), 404 for an alarm or a message (its push
can be faster), 409 «Bitte nochmals versuchen», 429. `DELETE /api/crew/session` answers 204 also for a session that is
over or was never there, so a phone can repeat it.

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
| `nobody` | 422 | nobody would get it |
| `not_a_choice` | 422 | the question has no such answer |
| `officers_only` | 403 | officers only |
| `phone_muted` | 409 | the member switched its alarms off |
| `phone_not_registered` | 409 | it has no push token yet |
| `phone_of_another` | 409 | somebody else is signed in on it |
| `phone_unknown` | 404 | no phone of this member |
| `too_long` | 413 | too long |
| `too_many_absences` | 409 | too many absences |
| `too_many_phones` | 409 | too many phones |
| `unknown_group` | 422 | unknown group |
| `crew_sender_mode` | 409 | sending has another mode than `expected_mode`; `mode` is the one of now |

Orders by hand, `/api/station/dispatch` and `/api/admin/dispatch`; also `crew_sender_mode`, `invalid`, `nobody` and
`too_long`:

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
| `signed_out` | 401 | the admin's session is over |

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

- A server that starts while the database is down rings nobody until it is back. The source has to repeat its alarm.
- A phone can ring twice when the server dies while it sends. In doubt it rings.
- While the database is down, two servers at once (during a deploy) can show one alarm twice.

## The first admin

```bash
python -m app.admin "Muster Anna"   # a name on the roster, or an id
```

prints a link that works once, for 15 minutes.
