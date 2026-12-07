# Moot container image: builds the browser client with Node and serves it from Python.
#
#   docker build -t moot .
#   docker run --rm -p 8000:8000 -v moot-data:/srv/moot \
#       -e MOOT_WIZARD_LOGIN=merlin -e MOOT_WIZARD_PASSWORD='a long password' moot
#
# The world database and session cookie key live in /srv/moot. MOOT_VERSION is
# exposed via GET /api/auth (e.g. --build-arg MOOT_VERSION=v0.1.0; defaults to dev).
# deploy/docker-entrypoint.sh initializes a fresh world on first boot and maps
# environment variables to `moot serve` flags. See docs/deploy.md for Docker Compose + Caddy.

FROM node:26-trixie-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build


FROM python:3.13-slim-trixie
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
WORKDIR /app
# The dependencies first, so that a change to the code alone reuses their layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen --no-install-project
COPY moot/ moot/
COPY README.md LICENSE ./
# The guides, which moot.gateway.guide.guide_dir finds beside the package in a source tree.
COPY docs/guide/ docs/guide/
RUN uv sync --no-dev --frozen
# Where moot.gateway.app.web_dir finds the client in a source tree: web/dist beside the package.
COPY --from=web /src/web/dist web/dist

# The server runs as moot (uid and gid 10001); the entrypoint starts as root only
# to chown /srv/moot when mounted from a fresh host volume.
RUN groupadd --gid 10001 moot \
    && useradd --uid 10001 --gid moot --home-dir /srv/moot --no-create-home --shell /usr/sbin/nologin moot \
    && mkdir -p /srv/moot \
    && chown moot:moot /srv/moot
COPY deploy/docker-entrypoint.sh /usr/local/bin/moot-entrypoint
# Last, so that a new tag reuses every layer above.
ARG MOOT_VERSION=dev
ENV PATH=/app/.venv/bin:$PATH \
    MOOT_DB=/srv/moot/world.sqlite \
    MOOT_VERSION=$MOOT_VERSION
VOLUME /srv/moot
EXPOSE 8000
ENTRYPOINT ["moot-entrypoint"]
