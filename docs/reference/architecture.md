# Architecture

Python 3 stdlib HTTP server (`ThreadingHTTPServer`), React + Vite front end,
SQLite in WAL mode for state and events, and a persistent runner daemon driving
`pi --mode rpc` over stdio.

<ArchifyDiagram
  name="architecture-overview"
  alt="Pythagoras system architecture showing Web UI, Chat Channels, Python Portal, SQLite WAL, Persistent Runner daemon, pi --mode rpc, Managed Add-ons, and LLM Providers"
  caption="High-level system architecture: the Python web portal talks to the persistent runner daemon over a Unix socket while both share SQLite WAL storage."
/>

## Fire and forget

The property everything else follows from: **a run belongs to the runner daemon,
not to an HTTP request or a browser tab**.

`POST /api/sessions/:id/prompt` returns as soon as `pi` accepts the message. The
browser can close immediately. Every durable event `pi` emits is appended to the
`events` table in SQLite WAL with a monotonic positive `seq` and broadcast over
the Unix socket to any connected web portal. The SSE endpoint
(`GET /api/sessions/:id/events?since=<seq>`) replays everything after the
client's cursor, emits a `caught-up` marker, and then tails live.

<ArchifyDiagram
  name="session-event-stream"
  alt="Sequence diagram of prompt acceptance, SQLite WAL event persistence, runner survival across portal restarts, and SSE reconnect replay"
  caption="End-to-end prompt submission, durable event persistence, zero-downtime portal restart reattachment, and SSE replay."
/>

Four event types are strictly live (never persisted to SQLite) and are emitted
with a negative `seq` so they never move the client's replay cursor:
`queue_update`, `extension_ui_request`, `extension_ui_cancel`, and
`portal_prefill`. Persisting an extension dialog would replay a dead prompt to
future page loads; persisting `portal_prefill` would bloat the log with
hundreds of transient progress ticks per prompt.

## Persistent runner & live updates

`python3 -m pythagoras.runner` (`pythagoras/runner.py`) owns all running
`pi --mode rpc` processes independently of the web portal (`pythagoras/app.py`).

- Communication uses newline-delimited JSON over a Unix domain socket
  (`/data/run/runner.sock`, override with `RUNNER_SOCKET`).
- Because the runner writes durable events directly to SQLite (WAL mode), events
  produced while the portal container or process is restarting are preserved and
  replayed automatically once the portal reconnects.
- On startup, `SessionManager.attach_runner()` queries active sessions from the
  runner, adopts them as `RemotePiClient` handles, and only marks sessions
  `interrupted` if they are no longer alive in the runner.
- In Docker Compose, `runner` (`pythagoras-runner`) runs as a sibling container
  sharing `/data` and `/workspaces`; in source deployments, the portal
  auto-starts a detached runner unless `RUNNER_AUTOSTART=0` or
  `RUNNER_MODE=inprocess`.

See [Live updates & persistent runner](/guide/updates) for the git-tag
auto-updater (`git`, `docker`, and `notify` modes).

## Executors

Both executors satisfy the same `PiRpcClient` (`pythagoras/pi_rpc.py`)
interface, speaking newline-delimited JSON over `pi --mode rpc` stdio.

### `host` (default)

`HostExecutor` launches `pi --mode rpc --session-dir <dir>` as a child process
of the runner (or portal in `RUNNER_MODE=inprocess`), working directly inside
the mounted workspace directory under `/workspaces`.

The trade-off is isolation: `pi` runs with the runner process's permissions.

### `container`

`ContainerExecutor` runs `pi --mode rpc` inside a throwaway Docker container
(`docker run -i`) with only the task's workspace and session directory mounted.
Capabilities are dropped (`--cap-drop=ALL`), `no-new-privileges` is enabled,
memory/CPU/PID ceilings (`TASK_MEMORY_MB`, `TASK_CPUS`, `TASK_PIDS_LIMIT`) are
enforced, and containers are labelled so a crashed host can reap them.

Set `EXECUTOR=container` and keep `/var/run/docker.sock` mounted.

## Session lifecycle

Opening a session page does **not** launch `pi`: `GET /api/sessions/:id/config`
reads stored session settings when no process is running (`live: false`). A `pi`
process starts lazily on the first prompt, on `GET /api/sessions/:id/models`, or
when mutating per-session config.

On start:

1. Build `launch_opts` (`workspacePath`, `provider`, `model`, `thinkingLevel`,
   `piSessionFile`, browser/routine/role metadata).
2. Spawn `pi --mode rpc --session-dir <SESSION_DIR>/<id>` via the configured
   executor. `--provider` and `--model` are intentionally omitted from CLI args
   so an offline local provider in `settings.json` cannot cause a fatal startup
   exit.
3. Call `apply_initial_model()` (`pythagoras/executors.py`) over RPC
   (`set_model` and `set_thinking_level`). If the requested provider or model is
   unavailable, `pi` logs a warning and stays alive on its fallback model.
4. Persist `pi_session_file` on the session row so restarting `pi` reopens the
   same conversation rather than starting fresh.
5. Attach reader threads (`stdout` JSONL events, `stderr` tail capture, process
   exit monitor) and stream events into SQLite WAL and live subscribers.

## Data

All durable portal state lives in SQLite WAL (`DATA_DIR/portal.db`, defined in
`pythagoras/db.py`):

| Table | Holds |
| --- | --- |
| `sessions` | Task, agent, and routine sessions: title, workspace, status, per-session provider/model/effort, pinned, `pi_session_file`, channel/routine keys, browser toggle |
| `events` | Append-only event log, indexed by `(session_id, seq)` |
| `canvases` | Stored session documents, content, revisions, streaming status, and agent read revisions |
| `channels` | Configured channels, slugs, credentials, instructions, and progress/tool relay toggles |
| `routines` | Scheduled instructions (cron or one-off `run_at`), session mode, injection-guard flag, report destination, and last-run state |
| `people` | Platform-scoped sender identities (`<slug>:<sender_id>`), display names, roles, notes, and first/last seen timestamps |
| `questions` | Pending colleague approval requests (`ask_primary`) awaiting the primary user's reply |
| `grants` | One-time, 15-minute exact-command approvals scoped to one conversation |
| `notes` | Out-of-band messages (routine reports, deferred replies) folded into a conversation's next turn |
| `tool_rules` | Standing per-person or per-role tool allowlist rules (`Allowed anyway`) |
| `audit` | Guard, stranger refusal, approval, and browser audit log |
| `settings` | Portal-wide overrides, add-on config, voice presets, and updater policy |

Migrations run in place with `ALTER TABLE` and idempotent indexes on boot so
upgrades preserve existing databases.

## Supporting subsystems

- **Front end (`web/`):** React + Vite SPA with `react-router-dom`. Every view
  (`/sessions`, `/agent`, `/routines`, `/browser`, `/audit`, `/s/:id`,
  `/settings/:tab`) has its own URL served through the Python server's SPA
  fallback.
- **Channel loader & supervisor (`channel_loader.py`, `channel_supervisor.py`):**
  Discovers builtin channel packages from `channels/` and third-party packages
  from `CHANNELS_DIR/node_modules`. Supports both Node/ESM channel packages
  (executed over a lightweight stdio JSON-lines bridge subprocess) and native
  Python channel modules (`channel.py` exporting `manifest` and `start`).
  Installation shells out to `npm install` in `CHANNELS_DIR`.
- **Routine supervisor (`routine_supervisor.py`, `routine_cron.py`):**
  Evaluates five-field cron schedules and one-off `run_at` timestamps, launching
  routine sessions in `AGENT_HOME` and routing reports via the channel
  supervisor.
- **llama.cpp prefill proxy (`llama_progress.py`, `llama_session_cache.py`):**
  A loopback proxy that injects `return_progress: true` into streaming local
  `llama-server` requests and emits live `portal_prefill` progress ticks before
  the first token arrives, plus optional slot-snapshot disk caching via
  `LLAMA_DISK_CACHE_MODELS`.
- **Managed add-ons (`browser_service.py`, `browser_proxy.py`, `voice_service.py`):**
  Communicate directly with the host Docker Engine over `/var/run/docker.sock`
  (`docker_sock.py`) to install, start, stop, and proxy the Browser and Voice
  containers without bundling a Docker CLI.
