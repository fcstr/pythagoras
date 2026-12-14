<p align="center">
  <img src="assets/hero.png" alt="Pythagoras" width="620">
</p>

<p align="center">
  A web front end for the <a href="https://github.com/earendil-works/pi">pi coding agent</a>, built to be
  left alone.<br>
  <strong>Give it a task, close the browser, come back later and read what it did.</strong>
</p>

<p align="center">
  <a href="docs/index.md">Documentation</a> ·
  <a href="docs/guide/deploying.md">Deploying</a> ·
  <a href="docs/guide/updates.md">Live updates</a> ·
  <a href="docs/channels/writing-a-channel.md">Write a channel</a>
</p>

---

Runs are owned by the server, not by your tab. Every durable event pi emits is appended to a
SQLite WAL event log by a persistent runner daemon, so reconnecting — even across a web portal
restart or live update — replays exactly what you missed and continues live.

A fresh agent session starts at **roughly 3.8k tokens** of system context — the agent's
identity and memory, its tool schemas, and a one-line listing of every installed skill. Skill
bodies are read when the agent reaches for one, not loaded up front. Measured rather than
budgeted, and it grows with what you install: each MCP server registered as direct tools
adds 150–300 tokens per tool.

## Quick start

```bash
cp .env.example .env      # set PORTAL_PASSWORD and your provider key
docker compose up -d --build
```

Then open `http://<host>:4100`.

Compose starts two containers sharing the `portal-data` volume: `pythagoras-runner` (which owns
running `pi --mode rpc` processes) and `pythagoras` (the Python web portal). Both use host
networking, so pi and its extensions reach services on the box at `127.0.0.1` — a `llama.cpp`
server on `:8080`, for example — exactly as they would outside a container.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/public/diagrams/architecture-overview-dark.svg" />
  <img src="docs/public/diagrams/architecture-overview-light.svg" alt="Pythagoras system architecture: Web UI and Chat Channels connect to the Python portal, which communicates over a Unix socket with the persistent runner daemon owning pi --mode rpc processes, sharing SQLite WAL storage and optional Browser/Voice add-ons." />
</picture>

The browser never drives the agent. Submitting a prompt (`POST /api/sessions/:id/prompt`)
returns as soon as pi *accepts* it; the run continues under `pythagoras-runner`. Every durable
event is persisted to SQLite with a monotonic `seq`, and the client reconnects with `?since=`
so nothing is lost and nothing is duplicated.

## Execution modes

| `EXECUTOR` | What it does |
|---|---|
| `host` (default) | `pi --mode rpc` runs inside the runner container (or host), working directly on the repos mounted at `/workspaces`. Fast, real git, full access to those directories. |
| `container` | Each task gets its own container with only its workspace mounted, dropped capabilities, `no-new-privileges`, and memory/CPU/PID caps. Needs the Docker socket mount. |

pi has **no approval prompts** — by design it runs with the permissions of its process
("real isolation needs to come from the OS or a container boundary"). That is what makes
unattended runs possible, and also why `PORTAL_PASSWORD` is required and why the portal
should stay on Tailscale/LAN rather than the public internet.

## Session controls & Settings

Per-session controls live directly in the **pills under the composer** — searchable model
picker, effort slider, live context usage donut, auto-compaction toggle, and compact-now —
alongside built-in **Canvases**, **Terminal**, and optional **Voice** and **Browser** controls.

**Settings** (bottom of the sidebar, or `/settings`) configures the whole portal:

- **General** — default provider, model, thinking level, compaction (`Keep recent`), and default
  routine report destination.
- **Channels** — configure and supervise Telegram, Slack, Discord, Webhook, or custom channel
  packages.
- **People** — roster, roles (`Primary`, `Colleague`, `Guest`, `Blocked`), approvals, and
  per-tool rules.
- **Add-ons** — one-click Docker install and lifecycle controls for **Browser** (Chromium +
  KasmVNC + Playwright MCP) and **Voice** (Whisper.cpp + Breeze-TTS-2).
- **Skills** — create, edit, toggle, and import skills from GitHub repositories.
- **MCP** — manage `mcp.json` servers via paste, form, or raw JSON.
- **Extensions** — install, configure, update, and remove pi packages (plus per-extension config
  pages).
- **Updates** — git-tag live auto-updater (`git`, `docker`, and `notify` modes) with zero
  session interruption when `pythagoras-runner` is connected.
- **Advanced** — direct validated editor for pi's `settings.json`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PORTAL_PASSWORD` | — | **Required.** Shared password for the UI. |
| `PORTAL_SECRET` | random | HMAC key for the auth cookie. Set it so logins survive restarts. |
| `PORT` | `4100` (Compose) / `3000` (direct) | HTTP listen port. |
| `WORKSPACES_DIR` | `/root/repos` | Host directory mounted at `/workspaces` (`WORKSPACE_ROOT`) in Compose. |
| `EXECUTOR` | `host` | `host` or `container`. |
| `RUNNER_SOCKET` | `/data/run/runner.sock` | Unix domain socket shared between the web portal and `pythagoras-runner`. |
| `PI_PROVIDER` / `PI_MODEL` / `PI_THINKING_LEVEL` | — | Optional overrides (left empty in `docker-compose.yml` so pi's `settings.json` decides). |
| `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY` | — | Provider credentials forwarded to `pi`. |
| `TASK_MEMORY_MB` / `TASK_CPUS` / `TASK_PIDS_LIMIT` | `2048` / `2` / `512` | Per-task caps in `container` mode. |

See [docs/reference/configuration.md](docs/reference/configuration.md) for the complete list.

## Sessions and workspaces

A **workspace** is a folder pi works in; a **session** is a conversation against one.
Creating a session defaults to making a fresh workspace — name it however you like and the
folder is slugified (`"Cool Project"` becomes `cool-project`), with the session taking that
same name. Pick an existing workspace from the dropdown to continue in one you already have.

Each session has its own pi conversation, workspace, and status. The sidebar shows
them all with a live status dot: running, idle, error, or **interrupted** — meaning the
runner (or an in-process portal) restarted while that task was mid-run. Sending another
message resumes the conversation.

## Limitations

- Active sessions survive a **web portal restart or live update** when connected to the
  persistent `pythagoras-runner` daemon (default). If `pythagoras-runner` itself restarts — or
  if the portal is forced into `RUNNER_MODE=inprocess` — in-flight runs stop and are marked
  `interrupted`; pi's session file and the SQLite transcript remain intact so sending another
  message continues the conversation.
- Two sessions pointed at the same workspace in `host` mode will edit the same working tree.
  Use `container` mode or separate workspaces if you want to run those in parallel.

## Documentation

Full docs live in `docs/` and are built with VitePress.

```bash
npm run docs         # dev server
npm run docs:build   # static build into docs/.vitepress/dist
```
