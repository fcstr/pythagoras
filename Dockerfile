# pi requires Node >= 22.19
FROM node:22.24.0-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS build
WORKDIR /app
COPY .npmrc package.json package-lock.json ./
COPY web/package.json web/
COPY docs/package.json docs/
RUN npm ci
COPY web web
RUN npm run build -w @pythagoras/web

FROM node:22.24.0-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
WORKDIR /app

# Python 3 for the Pythagoras backend, plus git/openssh/curl/wget and OS sandbox tools.
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 git openssh-client ca-certificates curl wget sudo file util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system pi-sandbox \
    && useradd --system --gid pi-sandbox --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin pi-tools

# uv, so the agent can run Python tooling — a large share of MCP servers are
# Python and are launched with uvx.
COPY --from=ghcr.io/astral-sh/uv:0.12.1@sha256:cf4eedcaa81655197f625739489effcbe71b61ceb1506f332c3facae5deceded /uv /uvx /usr/local/bin/

RUN npm install -g --ignore-scripts --no-audit --no-fund @earendil-works/pi-coding-agent@1.10.0 && npm cache clean --force

COPY pythagoras pythagoras
COPY --from=build /app/web/dist web/dist

# The builtin channel packages. Loaded from here at runtime; third-party ones
# are installed into CHANNELS_DIR on the data volume instead, so they survive
# an image rebuild.
COPY channels channels

# Skills the portal ships. Loaded from here for every session; anything the
# agent writes goes to the data volume instead.
COPY skills skills
COPY deploy/voice deploy/voice

ARG PYTHAGORAS_VERSION=dev
ENV PYTHAGORAS_VERSION=$PYTHAGORAS_VERSION
ENV PATH=/data/bin:$PATH
ENV PORT=4100 \
    DATA_DIR=/data \
    SESSION_DIR=/data/sessions \
    WORKSPACE_ROOT=/workspaces \
    CHANNELS_DIR=/data/channels \
    AGENT_HOME=/data/agent-home \
    HOME=/data/home
RUN mkdir -p /data/home /data/bin /workspaces
EXPOSE 4100
VOLUME /data
CMD ["python3", "-m", "pythagoras"]
