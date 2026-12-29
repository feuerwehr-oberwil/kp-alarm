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

# The migrations build what the models say, and openapi.json is up to date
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
