db := "postgresql+asyncpg://alarm@localhost:5436"

# for recipes that load the app without running it
export SECRET_KEY := env("SECRET_KEY", "only-for-development-only-for-development")
export DATABASE_URL := env("DATABASE_URL", db + "/alarm")

# List the recipes
default:
    @just --list

# Install the packages of the server and the web part
setup:
    cd server && uv sync -q
    @if [ -f web/package.json ]; then cd web && pnpm install --prefer-offline; fi

_db:
    @docker compose -f compose.dev.yml up -d --wait --no-recreate db 2>/dev/null || docker compose -f compose.dev.yml up -d --wait db

# Database, server on :8100 and web on :5180
dev: _db setup
    #!/usr/bin/env bash
    set -euo pipefail
    trap 'kill 0' EXIT
    export DATABASE_URL={{db}}/alarm
    export PUBLIC_URL=${PUBLIC_URL:-http://localhost:5180}
    (cd server && uv run alembic upgrade head && uv run uvicorn app.main:app --reload --port 8100) &
    if [ -f web/package.json ]; then (cd web && pnpm dev --port 5180 --strictPort) & fi
    wait -n

# Every check, in parallel
[parallel]
ci: server-lint server-types server-schema server-test web-ci sounds-test android-ci ios-ci

server-lint:
    cd server && uv run ruff format --check . && uv run ruff check .

server-types:
    cd server && uv run mypy app

# The migrations build what the models say, and openapi.json and docs/station-files are up to date
server-schema: _db
    #!/usr/bin/env bash
    set -euo pipefail
    cd server
    name=alarm_schema_$$
    export DATABASE_URL={{db}}/$name
    sql() { docker compose -f ../compose.dev.yml exec -T db psql -qU alarm -d postgres -c "$1"; }
    sql "create database $name"
    trap 'sql "drop database if exists $name with (force)"' EXIT
    uv run alembic upgrade head
    uv run alembic check
    uv run python -m app.openapi --check openapi.json
    uv run python -m app.station.contract --check ../docs/station-files

# Tests on Postgres. Extra words go to pytest: `just server-test -k intake`
server-test *args: _db
    cd server && TEST_DATABASE_URL={{db}} uv run pytest -q -n 6 {{args}}

# The web part's own `ci` script, once it exists
web-ci:
    @if [ -f web/package.json ]; then cd web && pnpm run ci; else echo "web: nothing yet"; fi

# What of the iPhone app needs no Mac (ios/README.md)
ios-ci:
    node ios/scripts/ci.mjs

# The main paths in a browser, against a real server. Not part of `just ci`: it builds the pages and takes longer
e2e: _db setup
    cd web && pnpm e2e

# The alarm sounds are what their script makes
sounds-test:
    node --test sounds/make.test.mjs

# Tests and lint of the Android app. The pages stay out: the web part may be building them at this moment
android-ci:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -z "${ANDROID_HOME:-}" ] || [ -z "${JAVA_HOME:-}" ]; then echo "android: SKIPPED, ANDROID_HOME and JAVA_HOME are not set"; exit; fi
    cd android && ./gradlew -q testDebugUnitTest lintRelease -x web && echo "✓ android"

# The pages and a debug APK (android/app/build/outputs/apk/debug)
android-debug:
    cd web && pnpm build:android
    cd android && ./gradlew -q assembleDebug

# The signed Android release and its check: `just android-release`, `just android-release --without-firebase`
android-release *args:
    cd web && pnpm build:android
    cd android && ./gradlew -q bundleRelease assembleRelease
    python3 android/scripts/check-release.py {{args}}

# Write server/openapi.json (the web part makes its types from it)
openapi:
    cd server && uv run python -m app.openapi openapi.json

# Write docs/station-files/ (a publisher tests its files against them)
station-files:
    cd server && uv run python -m app.station.contract ../docs/station-files

# A new migration from the models
migration what: _db
    #!/usr/bin/env bash
    set -euo pipefail
    cd server
    name=alarm_migration_$$
    export DATABASE_URL={{db}}/$name
    sql() { docker compose -f ../compose.dev.yml exec -T db psql -qU alarm -d postgres -c "$1"; }
    sql "create database $name"
    trap 'sql "drop database if exists $name with (force)"' EXIT
    uv run alembic upgrade head
    uv run alembic revision --autogenerate -m "{{what}}"

# The image as it is deployed
image:
    docker build -t kp-alarm .

# The image starts on an empty database, serves the pages, and a nightly copy comes back with its own programs
image-test: image
    #!/usr/bin/env bash
    set -euo pipefail
    db=alarm_image_$$
    trap 'docker rm -f $db-app >/dev/null 2>&1; docker rm -f $db >/dev/null 2>&1' EXIT
    docker run -d --name $db -p 127.0.0.1::8000 --tmpfs /var/lib/postgresql \
        -e POSTGRES_USER=alarm -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18-alpine >/dev/null
    for _ in {1..60}; do docker exec $db pg_isready -qh localhost -U alarm && break; sleep 0.5; done
    # In the network of the database, so that both find it at localhost
    url=postgresql+asyncpg://alarm@localhost:5432
    docker run -d --name $db-app --network container:$db -e DATABASE_URL=$url/alarm -e SECRET_KEY -e PUSH_MODE=shadow kp-alarm >/dev/null
    at=http://$(docker port $db 8000 | head -1)
    curl -fsS --max-time 5 --retry 60 --retry-all-errors --retry-delay 1 --retry-max-time 60 -o /dev/null $at/api/health 2>/dev/null || { docker logs $db-app; exit 1; }
    page=$(curl -fsS --max-time 5 $at/)
    [[ $page == *'<div id="root">'* ]] || { echo "✗ no page"; exit 1; }
    echo "✓ the image starts"
    docker run --rm --network container:$db -e IN_IMAGE=1 -e TEST_DATABASE_URL=$url kp-alarm \
        sh -c 'uv sync -q --locked && pytest -q -p no:cacheprovider tests/test_backup.py'

# The release before this one starts on the new tables, and its alarm path works: so a deploy can go back
previous-release ref="origin/main":
    #!/usr/bin/env bash
    set -euo pipefail
    old=$(mktemp -d) db=alarm_previous_$$
    trap 'kill %1 2>/dev/null || true; docker rm -f $db >/dev/null 2>&1; rm -rf "$old"' EXIT
    git archive {{ref}} | tar x -C "$old"
    docker run -d --name $db -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql \
        -e POSTGRES_USER=alarm -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18-alpine \
        -c fsync=off -c max_connections=300 >/dev/null
    for _ in {1..60}; do docker exec $db pg_isready -qh localhost -U alarm && break; sleep 0.5; done
    export TEST_DATABASE_URL=postgresql+asyncpg://alarm@$(docker port $db 5432 | head -1)
    # In template1: every database that is made from now on has the new tables, also those of the old tests
    (cd server && DATABASE_URL=$TEST_DATABASE_URL/template1 uv run alembic upgrade head)
    docker exec $db createdb -U alarm started
    cd "$old/server" && uv sync -q --locked
    export DATABASE_URL=$TEST_DATABASE_URL/started PUSH_MODE=shadow
    key=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
    export INTAKE_KEYS="{\"centre\": \"$key\"}"
    export PORT=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
    # The start command of its image. One without app/migrate.py refuses newer tables: only the server itself is tried
    start='exec uvicorn app.main:app --port $PORT'
    if [ -f app/migrate.py ]; then start=$(sed -n 's/^CMD //p' ../Dockerfile | python3 -c 'import json, sys; print(json.load(sys.stdin)[2])'); fi
    echo "$start"
    uv run sh -c "$start" &
    curl -fsS --max-time 5 --retry 60 --retry-all-errors --retry-delay 1 --retry-max-time 60 http://127.0.0.1:$PORT/api/health 2>/dev/null
    echo " ✓ {{ref}} starts on the new tables"
    # One person with a phone, and one alarm through the running server
    uv run python - <<'PY'
    import asyncio
    from app.db import sessions
    from tests import support
    async def main():
        async with sessions() as db:
            anna = await support.person(db, "Muster Anna", "1", rings=True)
            await support.give_phone(db, anna, "anna")
            await support.set_groups(db, [support.group("g1", "1", codes=["RIC-1"])])
    asyncio.run(main())
    PY
    said=$(curl -fsS --max-time 10 -X PUT http://127.0.0.1:$PORT/api/intake/alarms/A-1 \
        -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
        -d '{"title": "Brand", "address": "Beispielweg 1", "text": "", "codes": ["RIC-1"], "kind": "alarm", "dispatched_at": "2026-01-01T03:12:00+01:00"}')
    echo "$said"
    [[ $said == *'"phones":1,'* ]] || { echo "✗ the alarm would ring no phone"; exit 1; }
    unset PUSH_MODE INTAKE_KEYS
    uv run pytest -q -n 4 tests/test_intake.py tests/test_sending.py tests/test_alarms.py
