# Alarm app for fire services

A server and phone apps that alarm the members of a volunteer fire service on their own phones, and
collect who is coming.

**Not released.** This is under construction. Do not rely on it for real alarms.

| Folder | Holds |
| --- | --- |
| `server/` | FastAPI and Postgres: people, alarms, answers, sending. One image that also serves `web/` |
| `web/` | the member's pages and the admin page (React, Vite) |
| `android/`, `ios/` | the phone apps: they ring loud, also when closed |

It does not find out about incidents by itself: a program of the station tells it, over HTTP. People and groups
come from files the station publishes.

`sounds/` holds the alarm sounds of both apps and the script that makes them. Each app has its own README.

## Development

Needs [uv](https://docs.astral.sh/uv/), [just](https://just.systems/) and Docker (for Postgres).

```bash
just setup   # packages
just dev     # database, server on :8100, web on :5180
just ci      # every check
(cd web && pnpm front-drift)   # the parts copied from KP Front are still the same
```

[server/README.md](server/README.md) has the settings and the doors, [docs/run-book.md](docs/run-book.md) what to do
when something is wrong.

The shown name, the app id and the repository name stand in `brand.json` and nowhere else.

Licence: AGPL-3.0-or-later.
