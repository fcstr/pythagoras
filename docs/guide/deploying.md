# Deploying

Pythagoras ships as a container. It expects to run somewhere private — there is
a single password and no per-user separation, so put it behind Tailscale or a
VPN rather than on a public address.

## Docker Compose

```bash
git clone https://github.com/fcstr/pythagoras.git
cd pythagoras
```

Create a `.env` next to `docker-compose.yml`:

```bash
PORTAL_PASSWORD=something-long
PORTAL_SECRET=$(openssl rand -hex 32)
WORKSPACES_DIR=/root/repos
```

`PORTAL_SECRET` signs the login cookie. Leave it out and logins are invalidated
on every restart, which is exactly the annoyance you would expect.

Then:

```bash
docker compose up -d --build
```

The portal listens on `:4100`. Compose starts **two containers** sharing the
`portal-data` volume and `network_mode: host`:

- `pythagoras-runner` (`python3 -m pythagoras.runner`) — owns all running
  `pi --mode rpc` processes and writes durable events to SQLite.
- `pythagoras` (`python3 -m pythagoras`) — serves the web UI, HTTP API, SSE
  streams, channels, routines, and add-on proxies.

Because both use host networking, the portal binds `:4100` directly on the host
and `pi` reaches local services such as a `llama-server` at `127.0.0.1`.

## Installing add-ons

To install Browser or Voice from Settings:

- Keep the **Docker socket mount** and **host networking**.
- For Voice, configure **NVIDIA Container Toolkit** on the host.

Follow [Docker add-ons](/guide/add-ons) for installation, controls, storage and cleanup.

## Updating

For prebuilt GHCR images or git source checkouts, open **Settings → Updates**
to apply new `v*` release tags without interrupting active `pi` sessions — see
[Live updates & persistent runner](/guide/updates).

For local Docker Compose builds:

```bash
git pull && docker compose up -d --build
```

Your data lives on the `portal-data` volume, not in the image. Sessions,
transcripts, installed pi packages and installed channel packages all survive a
rebuild.

## Volumes

| Path | Holds |
| --- | --- |
| `/data` | Everything stateful — see below |
| `/workspaces` | The directories pi works in, mounted from `WORKSPACES_DIR` |
| `/var/run/docker.sock` | Managed Browser/Voice add-ons, Docker auto-updates, and `EXECUTOR=container` |

Inside `/data`:

| Path | Holds |
| --- | --- |
| `/data/portal.db` | Sessions, event log, canvases, channels, routines, people, settings |
| `/data/run/runner.sock` | Unix domain socket connecting `pythagoras` to `pythagoras-runner` |
| `/data/sessions/<id>` | Per-session working area |
| `/data/home` | `HOME` for pi — `~/.pi/agent`, its settings and packages |
| `/data/channels` | Installed third-party channel packages |
| `/data/agent-home` | The agent's fixed working directory |
| `/data/bin` | CLIs you add yourself — on `PATH`, survives rebuilds |

`HOME` deliberately points at the volume. Otherwise every image rebuild would
silently wipe the pi packages you installed.

## Installing command-line tools

Updating rebuilds the image, so anything installed into the container's own
filesystem is lost — `apt-get install` or `npm i -g` inside a running container
survives a restart, which makes it look like it stuck, and then disappears on
the next deploy.

Three places that do survive, in the order worth reaching for:

**Nowhere.** `npx -y <package>` needs no install. Its cache lives under `HOME`,
which is on the volume, so only the first run pays the download. Most MCP
servers are published this way. The Python equivalent is `uvx <tool>`; `uv` and
`uvx` ship in the image, and `uv` fetches its own interpreter on first use, so
there is no Python to install either.

**`/data/bin`.** On `PATH` for the portal and everything pi launches, and on the
volume. Drop a binary there — no redeploy, no image change:

```bash
docker exec pythagoras sh -c "curl -fsSL <url> -o /data/bin/tool && chmod +x /data/bin/tool"
```

**The Dockerfile.** For anything that should be part of the deployment rather
than a local fix — it is versioned, reproducible, and rebuilt on every update
anyway. This is the right home for `apt-get install` lines.

## Environment

Everything here is optional except the password.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORTAL_PASSWORD` | — | Required. The single login password. |
| `PORTAL_SECRET` | random | Signs the session cookie. Set it to survive restarts. |
| `PORT` | `4100` (Compose) / `3000` (direct) | Port to listen on. |
| `EXECUTOR` | `host` | `host` or `container` — see [Architecture](/reference/architecture#executors). |
| `RUNNER_SOCKET` | `/data/run/runner.sock` | Unix socket connecting the portal to `pythagoras-runner`. |
| `RUNNER_AUTOSTART` | `0` (Compose) / `1` (direct) | Auto-start a detached runner when running natively outside Compose. |
| `PORTAL_CONTAINER_NAME` | `pythagoras` | Portal container name (shared by managed Voice networking and Docker updates). |
| `WORKSPACE_ROOT` | `/workspaces` | Where workspaces live inside the container (bound from `WORKSPACES_DIR` in Compose). |
| `CHANNELS_DIR` | `/data/channels` | Where third-party channel packages install. |
| `AGENT_HOME` | `/data/agent-home` | The agent session's working directory. |
| `PI_PROVIDER` | — | Overrides pi's `defaultProvider`. |
| `PI_MODEL` | — | Overrides pi's `defaultModel`. |
| `PI_THINKING_LEVEL` | — | Overrides pi's `defaultThinkingLevel`. |

The three `PI_*` variables are **overrides, not defaults**. Leave them empty and
pi's own `settings.json` decides — see
[the resolution order](/guide/settings#where-a-model-comes-from). They are empty
in `docker-compose.yml` for that reason.

Provider credentials (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`,
`GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENAI_API_KEY`, and anything else pi
understands) are forwarded to both the portal and `pythagoras-runner`.

See [Configuration](/reference/configuration) for the full variable reference.

## Portainer

`docker-compose.portainer.yml` pulls the prebuilt `ghcr.io/fcstr/pythagoras`
image for both `pythagoras-runner` and `pythagoras` instead of building locally
(and enables automatic `docker` mode in **Settings → Updates**). Point a
Portainer stack at it and set your environment variables. Note that the
Portainer file sets default fallbacks for `PI_PROVIDER`, `PI_MODEL`, and
`PI_THINKING_LEVEL` unless you override or clear them.

## Running from source

Requires **Python 3.11+** (backend and runner daemon) and **Node 22.19+**
(`pi` and building the React front end).

```bash
npm install
npm run dev          # builds web/dist if needed, then runs python3 -m pythagoras on :3000
```

Or with Vite hot reload during frontend development:

```bash
npm run dev:server   # Python API on :3000 (set PORT=4100 if preferred)
npm run dev:web      # Vite dev server, proxying to it
```

And the docs site you are reading:

```bash
npm run docs
```

## Publishing the docs

`.github/workflows/docs.yml` builds and deploys them to GitHub Pages on every
push to `main` that touches `docs/`, `channels/` or the workflow itself.

Enable GitHub Pages once by hand in the repository settings: **Settings → Pages →
Source → GitHub Actions**. Until Pages is enabled with **GitHub Actions** as
its source, `.github/workflows/docs.yml` still runs `npm run docs:build` to
verify the site builds and cleanly skips the deploy step.

The site is served from `/pythagoras/`, so `base` is set to match. On a custom
domain, where the site sits at the root, override it:

```yaml
- run: npm run docs:build
  env:
    DOCS_BASE: /
```
