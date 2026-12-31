# Working in this repository

The project alarms people for real. Three rules come before every other one:

1. **In doubt it rings.** A duplicate costs less than a missed alarm.
2. **Off until switched on.** Without settings the server sends nothing (`PUSH_MODE=off`).
3. **Nothing private in logs.** No push tokens, keys, e-mail addresses, invitations or positions of people. The
   server never receives a member's position, only «in the area» or «outside».

## Layout

- `server/app/`: one module per subject. `sending/` decides who rings and talks to the push service; it does not
  know the web part.
- `web/`, `android/`, `ios/`: see the README. The web's types are made from `server/openapi.json`.
- `brand.json`: the only place for the name, the app id and the repository name.

## Rules

- `just ci` before every merge. It runs everything, in parallel. GitHub also runs `just image-test` (the image, and a
  restore from a copy) and `just previous-release` (the live release on the new tables).
- Settings come from the environment only (`server/app/settings.py`), typed. A wrong value stops the start.
- A new route: run `just openapi`, and give it a row in the route walk (`server/tests/test_doors.py`).
- A changed table: `just migration "what it does"`; `just ci` compares the models with the migrations.
  A migration only adds: during a deploy the old server still runs on the new tables.
- This repository is public and serves any station. Tests, examples and texts use invented people and streets
  («Musterdorf»). No station's name, data or internal notes.
- Comments say what holds now and why, briefly. No dates, no history.
- Texts for users are German first, with en dashes (–). Code and commits are English.
- Tests prove a rule. None that test the framework.
