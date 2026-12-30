# Web

The member's pages and the admin page. The server serves them; the phones carry the member's pages in the app.

| Command | What it does |
| --- | --- |
| `pnpm dev` | Pages on `:5180`; `/api` goes to the server on `:8100`. `/?phone` acts as a phone, without one. |
| `pnpm build` | `dist/`: the pages the server serves |
| `pnpm build:android` | `dist-android/`: the member's pages for the Android app |
| `pnpm build:ios` | `dist-ios/`: the member's pages for the iPhone app |
| `pnpm icons` | Makes `public/icons/` from `icons/icon.svg` |
| `pnpm wire` | Types of the server's answers from `server/openapi.json`; `pnpm types` runs it |
| `pnpm e2e` | The main paths in a browser, against the real server on `:8190` with an invented station. Needs Docker; nothing leaves the computer. |
| `pnpm unused` | Files and exports that nothing uses (knip) |
| `pnpm run ci` | Types, lint, unused code, tests and the three builds, as in `just ci` |

## Pages

| Path | Page | Start |
| --- | --- | --- |
| `/`, `/crew#<invitation>` | «Meine Seite», the member's own pages | `src/crewStart.tsx` |
| `/admin`, `/admin#<sign-in link>` | People and phones, alarms by hand, the server's doors | `src/admin/start.tsx` |
| `/datenschutz` | What is stored and who sees it, for everybody | `src/privacy/start.tsx` |

## In the app

`src/native/main.tsx` is the app's start: the station door until the phone belongs to a station, then «Meine Seite».
The admin page is never part of it; the build stops if it is.

What the app must bring:

- **`Station`** (`src/native/station.ts`) – checks a station's address, keeps it, and forgets everything on leaving.
- **`CrewPhone`** (`src/lib/native/crewPhone.ts`) – sign-in, push, position and the phone's checks.
- Capacitor's `App`, `Filesystem` and `Share`.
- The start page for every path without a file, such as `/crew`, and the station's answers under `/api`.
- Android only: replace `https://station.invalid` in the page's security rule with the station's address.

Both interfaces have a stand-in for the browser: `src/crew/standIn.ts`.
