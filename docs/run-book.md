# Run book

What to do when something is wrong. The settings are in [server/README.md](../server/README.md).

⚠️ Until an alarm by hand reached a phone again, the alarm app is not there: alarm the other way your station has.

## A member says it did not ring

1. Open the alarm on the admin page and look for the person.
   - **Not on the list:** they are not in a group of this alarm, or they are not switched on for alarms.
   - **No phone:** they never signed in, or signed out. Send a new link.
   - **It rang:** the phone says so. Volume, another room, or an iPhone in silent mode without critical alerts.
   - **Sent, and nothing confirmed:** Google took the alarm, the phone said nothing: switched off, no network, or the
     system holds the app back. Look at what the phone says about itself in the list of people.
2. Repair what the phone's own set-up shows in red, together with the member.
3. Send a test alarm to this phone, locked and in the pocket. It counts only when it rings.
4. Several people at once: it is not the phone. Go on with the next part.

## The server does not start

`GET /api/health` does not answer, or the monitor of `HEARTBEAT_URL` reports. Read the last lines of the log.

| The log says | Do |
| --- | --- |
| `ValidationError` with the name of a setting | correct that setting. The value is not printed, because it can be a secret |
| `Somebody else held the tables for 60 seconds` | another start or a restore is at work. The host starts it again; if it comes again and again, look for what holds the database |
| an error of `alembic` or a migration | nothing was changed. [Go back one release](#go-back-one-release) |
| `The database is at the unknown revision` … `a wrong one?` | `DATABASE_URL` leads to another database |
| connection refused, time-out | the database is down. The server starts by itself when it is back |
| it starts, and health says 503 | with `PUSH_MODE=live`: Google does not take `FCM_SERVICE_ACCOUNT`. Else it cannot read the phones |
| `No heartbeat:` and a reason | the server runs, and an alarm would not go out as it should. The reason says why |

A server that runs without its database still rings from memory. Do not restart it until the database is back.

## Go back one release

⚠️ Only to the release that brought `server/app/migrate.py`, or a later one. An older one refuses tables that a newer
release changed, and does not start. When only such a one is left: repair forward, do not go back.

1. Deploy the release before again. Change nothing in the database, and never run a `downgrade`: it deletes data.
2. When the tables are newer, the log says `started without migrating`. That is right: a migration only adds, and CI
   runs the release before on the new tables.
3. Send a test alarm to one phone.

## Restore

A copy brings back an older day. Everything after it is lost: phones that signed in, people who were switched on or off.
Use it only when the database is gone or wrong.

⚠️ The other way of alarming stays in use until the last step.

1. Prove the copy first. Put the newest file from the backup folder and **a copy of** the private key into one folder,
   and build the image (`just image`):

   ```bash
   docker run --rm --user 0 -v "$PWD:/copy" kp-alarm \
     python -m app.restore /copy/kp-alarm_<name>_….dump.age --key /copy/key.txt --check
   ```

2. Stop the server. Make a new, **empty** database. Keep the old one as it is, if it still exists.
3. Restore. With the old database the command also lists whom the copy is wrong about:

   ```bash
   export RESTORE_DATABASE_URL=postgresql://…   # the new one, with its host and name
   export OLD_DATABASE_URL=postgresql://…       # leave it out when it is gone
   docker run --rm --user 0 -v "$PWD:/copy" -e RESTORE_DATABASE_URL -e OLD_DATABASE_URL kp-alarm \
     python -m app.restore /copy/kp-alarm_<name>_….dump.age --key /copy/key.txt
   ```

   - `Restored`: it is done, whatever comes after this line. Admins are signed out, links to sign in are gone, and no
     alarm and no Mitteilung that waited in the copy goes out. On this day there is no reminder of a Termin.
   - `Restore stopped`: nothing is in the new database.
   - Neither, because it was interrupted: unknown. Wait a minute, then look for the marker:

     ```bash
     psql "$RESTORE_DATABASE_URL" -c "SELECT detail FROM door_states WHERE door = 'restored'"
     ```

     One row: it is restored. `relation … does not exist`: the database is empty, start again.
4. Set `DATABASE_URL` to the new database and **`PUSH_MODE=off`**, and start the server. It takes no alarm and sends
   nothing, and the admin page works. The monitor of `HEARTBEAT_URL` reports: that is right.
5. Make a link for the first admin: `python -m app.admin "<name>"`.
6. On the admin page: who has the admin mark, and who is switched on? Both are as they were on the day of the copy.
7. End the phones that were signed out since then, a lost one first. Send a new link to everybody who signed in since
   then: ⚠️ **their phone does not ring until they sign in again.**
8. When the right people have a phone that rings, set `PUSH_MODE` back to `live`.
9. Send a test alarm to one phone. When it rings, confirm the restore on the admin page and tell the station that the
   alarm app is back.
10. Delete this folder: the copy of the key and the file. ⚠️ Never the two originals of the key.

Practise steps 1 to 3 with an empty database once a year.

## A key leaked

Change it at once, then look for traces. A changed setting needs a restart.

| What | Do | What it ends |
| --- | --- | --- |
| a key in `INTAKE_KEYS` | set a second source with a new key, move the program to it, then remove the old one | nothing |
| a key in `CONSUMER_KEYS` | the same. With the right `dispatch` it can ring people: look through the last alarms | nothing |
| `FCM_SERVICE_ACCOUNT` | make a new key for the account at Google, set it, wait for health 200, then delete the old key there | nothing |
| `SECRET_KEY` | set a new one, at least 32 random characters | every open invitation: send new ones |
| the password of the database | change it at the host and in `DATABASE_URL` | nothing |
| `MAIL_KEY`, `STATION_INDEX_TOKEN` | change it at the other service and here | nothing |
| `HEARTBEAT_URL` | make a new check at the monitor. Whoever has the address can hide a dead server | nothing |
| `client_secret` of `OFFSITE_BACKUP` | make a new secret in Microsoft Entra, delete the old one | nothing |
| the private `age` key | make a new pair, set `age_recipient`, wait a night, and [restore](#restore) the new copy with the new key into an empty database that you throw away afterwards (steps 1 to 3, the server goes on running). Only then delete the old copies, because whoever has the old key reads them, and the old key | the old copies |
| a phone, or a link to sign in | end this person's phones on the admin page and send a new link | this person's sign-ins |
| an admin's sign-in | another admin takes the admin mark away and gives it back | this person's sign-ins to the admin page |
| a readable copy of the database | everything above that is stored in it: end the phones of all people and invite them again | all sign-ins |

⚠️ Never remove the only intake key before the alarm program has the new one: no alarm would come in.

A key that was in a public repository or a chat has leaked, also when it was deleted a minute later.
