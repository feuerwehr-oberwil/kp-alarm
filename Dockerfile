# One image: the web part is built, then FastAPI serves it beside the API from one origin.
FROM node:24-slim AS web
WORKDIR /src/web
RUN npm install -g pnpm@10.18.3
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY brand.json /src/brand.json
COPY server/openapi.json /src/server/openapi.json
COPY web/ ./
RUN pnpm build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
# For the nightly copy (server/app/backup.py). ⚠️ The client must not be older than the database server.
COPY --chmod=644 server/postgresql.asc /etc/apt/keyrings/pgdg.asc
RUN echo "deb [signed-by=/etc/apt/keyrings/pgdg.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-18 age \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --create-home app && install -d -o app -g app /srv/server
USER app
WORKDIR /srv/server
COPY --chown=app:app server/pyproject.toml server/uv.lock ./
RUN uv sync --locked --no-dev
COPY --chown=app:app server/ ./
COPY --chown=app:app brand.json /srv/brand.json
COPY --from=web --chown=app:app /src/web/dist /srv/web
ENV WEB_DIR=/srv/web PATH=/srv/server/.venv/bin:$PATH
# A failed migration changes nothing and stops the start; a newer database does not (app/migrate.py).
CMD ["sh", "-c", "python -m app.migrate && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-proxy-headers"]
