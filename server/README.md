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
| `MAIL_URL`, `MAIL_KEY` | gets `{purpose, external_ref, to, name, link, expires_at}` per mail; `purpose` is `invitation` or `admin` | links are shown only |
| `PLAY_STORE_URL`, `APP_STORE_URL` | where members get the apps | no button |
| `STATION_NAME`, `LOCALE`, `LOGO_URL`, `ACCENT`, `CENTER` | what `GET /api/config` says about the station | neutral |
| `EINSATZ_URL` | where officers open the incident | no button |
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

An order by hand that ends with a 503 and the code `unknown` may have gone out: the same `external_ref` again says it,
or sends it, and rings nobody twice.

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

prints a link that works once, for 15 minutes.
