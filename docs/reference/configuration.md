# Configuration

Configuration comes from four places. Knowing which one wins saves a lot of
confusion.

## The four layers

| Layer | Set from | Applies to |
| --- | --- | --- |
| Session | The pills under the composer | One session |
| Portal | Settings → General | New sessions |
| Environment | Compose / `.env` | The deployment |
| pi | `~/.pi/agent/settings.json` | pi itself, everywhere |

For model, effort and provider, they resolve in that order — first non-empty
wins, with an automatic fallback behind pi:

```
session → portal override → environment → pi settings.json → fallback
```

When neither `PI_PROVIDER` nor `pi`'s `defaultProvider` is set:

- If a Google/Gemini key (`GEMINI_API_KEY` or `GOOGLE_API_KEY`, or a Google
  key pasted into `OPENROUTER_API_KEY`) is configured without a real
  `OPENROUTER_API_KEY`, the fallback selects `google` / `gemini-3.5-flash`.
- Otherwise, the fallback provider is `openrouter` with `thinkingLevel: "medium"`.

Everything past the session layer is a *default*. A session that has made its
own choice keeps it, and changing a default never rewrites a running session.

::: tip Empty means inherit
`PI_PROVIDER`, `PI_MODEL` and `PI_THINKING_LEVEL` are overrides, and they are
empty in `docker-compose.yml` on purpose. Give them a value and pi's own
`settings.json` can never be reached. The same is true in Settings → General:
an empty field inherits, and clearing one hands the setting back.
:::

## Core environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORTAL_PASSWORD` | — | **Required** for authentication. Leave empty only in local dev (prints a warning and leaves the portal open). |
| `PORTAL_SECRET` | random per boot | HMAC key signing the login cookie. Set a stable value so logins survive restarts. |
| `PORT` | `3000` (`4100` in Compose) | HTTP listen port. |
| `DATA_DIR` | `./data` (`/data` in Docker) | Directory holding `portal.db`, `voices/`, and `browser-profile/` (local mode). |
| `SESSION_DIR` | `./data/sessions` (`/data/sessions` in Docker) | Per-session `pi --session-dir` working directories. |
| `WORKSPACE_ROOT` | `./data/workspaces` (`/workspaces` in Docker) | Root directory for task workspaces (`WORKSPACES_DIR` is accepted as an alias; in Compose `WORKSPACES_DIR` selects the host directory mounted at `/workspaces`). |
| `CHANNELS_DIR` | `./data/channels` (`/data/channels` in Docker) | Directory where third-party channel packages install. |
| `AGENT_HOME` | `./data/agent-home` (`/data/agent-home` in Docker) | Working directory for the continuous agent and routines (`SOUL.md`, `PrimaryUser.md`, `MEMORY.md`). |
| `BIN_DIR` | `./data/bin` (`/data/bin` in Docker) | Persistent directory on `PATH` for user-installed CLI binaries. |
| `HOME` | `/data/home` (in Docker) | pi's home directory (`~/.pi/agent`), keeping packages and `settings.json` across container rebuilds. |
| `PI_CODING_AGENT_DIR` | `$HOME/.pi/agent` | Explicit override for pi's agent configuration directory. |
| `PI_BIN` | auto-discovered | Explicit path to the `pi` binary (otherwise resolved via `PATH` or local `node_modules`). |
| `PORTAL_CONTAINER_NAME` | `pythagoras` | Docker container name of the portal; used by the Docker auto-updater and managed Voice network namespace sharing. |
| `DOCKER_SOCKET` | `/var/run/docker.sock` | Unix socket path for talking to the host Docker Engine. |
| `SHELL` | `bash -il` | Shell command launched by the built-in PTY terminal (`/api/terminal`). |

## Executor and model overrides

| Variable | Default | Meaning |
| --- | --- | --- |
| `EXECUTOR` | `host` | `host` (child process of the runner) or `container` (one Docker container per task). |
| `PI_IMAGE` | `pythagoras-runner:latest` | Container image used by `EXECUTOR=container`. |
| `TASK_MEMORY_MB` | `2048` | Container executor memory ceiling in MiB. |
| `TASK_CPUS` | `2` | Container executor CPU limit. |
| `TASK_PIDS_LIMIT` | `512` | Container executor process limit. |
| `PI_PROVIDER` | — | Override for pi's `defaultProvider`. |
| `PI_MODEL` | — | Override for pi's `defaultModel`. |
| `PI_THINKING_LEVEL` | — | Override for pi's `defaultThinkingLevel`. |
| `LLAMA_BASE_URL` | — | Base URL of a local `llama.cpp` server (passed through for local setups). |
| `LLAMA_DISK_CACHE_MODELS` | — | Comma-separated model names eligible for per-session `llama.cpp` slot disk caching. |

Provider credentials — `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`,
`GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENAI_API_KEY`, and any other provider
environment variables `pi` understands — pass through to `pi` (and must also be
present on the `runner` service in Docker Compose).

## Updates and runner

| Variable | Default | Meaning |
| --- | --- | --- |
| `RUNNER_SOCKET` | `$DATA_DIR/run/runner.sock` | Unix domain socket shared between the web portal and `pythagoras-runner`. |
| `RUNNER_MODE` | `auto` | `auto` attaches to (or spawns) the persistent runner daemon; `inprocess` runs `pi` inside the portal process. |
| `RUNNER_AUTOSTART` | `1` (`0` in Compose) | Set to `0` when an external `pythagoras-runner` container or systemd unit manages the daemon. |
| `PYTHAGORAS_VERSION` | package version / git tag | Explicit semver version reported by the portal (set at Docker build time via `PYTHAGORAS_VERSION`). |
| `UPDATE_REPO` | `fcstr/pythagoras` (or `origin`) | Default GitHub `owner/repo` checked for `v*` release tags. |
| `GITHUB_TOKEN` | — | Optional GitHub token for authenticated tag checks against the GitHub API. |

## Browser add-on variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `BROWSER_EXTERNAL` | `false` | Set to `true` when managing the browser container externally (disables portal install/start/stop/remove actions). |
| `BROWSER_CDP_URL` | `http://127.0.0.1:9222` | Chromium DevTools Protocol endpoint attached by Playwright MCP. |
| `BROWSER_HOST` | `127.0.0.1` | Hostname for proxying the KasmVNC UI at `/browser-ui`. |
| `BROWSER_USER` | `agent` | Default KasmVNC username (overridden by UI settings). |
| `BROWSER_PASSWORD` | — | Default KasmVNC password (overridden by UI settings). |
| `BROWSER_PORT` / `BROWSER_HTTPS_PORT` | `3010` / `3011` | KasmVNC HTTP and HTTPS ports. |
| `BROWSER_VOLUME` | `pythagoras_browser-profile` | Docker named volume storing Chromium logins and cookies. |
| `BROWSER_STREAM_PORT` | `8082` | Internal frame-watcher stream port. |
| `BROWSER_BINARY` | auto-detected | Path to a local Chrome/Chromium executable when Docker is unavailable. |
| `TZ` | `Etc/UTC` | Timezone passed into the managed Chromium container. |

## Voice tuning variables

Normal deployments leave these unset and use the default parallel streaming
pipeline. They exist for latency benchmarking (see
[Voice pipeline comparison](/guide/voice-comparison)):

| Variable | Default | Meaning |
| --- | --- | --- |
| `VOICE_PIPELINE_MODE` | `parallel` | Set to `sequential` to disable overlapped STT/TTS streaming and use a separate login cookie. |
| `VOICE_COMPARISON` | `false` | Set to `true` to isolate a comparison instance's login cookie and label while testing parallel flags. |
| `VOICE_SENTENCE_CHUNKS` | `false` | Enable sentence-level submission during sequential pipeline tests. |
| `VOICE_TTS_PREFETCH` | `false` | Enable TTS prefetching ahead of playback during sequential pipeline tests. |
| `VOICE_STATUS_SPEECH` | `true` | Set to `false` to silence thinking and compaction filler announcements. |

## pi's `settings.json`

Lives at `$HOME/.pi/agent/settings.json` — `/data/home/.pi/agent/settings.json`
in the container (or `$PI_CODING_AGENT_DIR/settings.json`). Editable from
**Settings → Advanced**, which validates JSON before writing; a broken file
stops future sessions from starting.

```json
{
  "defaultProvider": "llama-server=http://192.168.1.101:8080",
  "defaultModel": "qwen36-35b-a3b-mtp",
  "defaultThinkingLevel": "high",
  "packages": ["npm:pi-llama-cpp"],
  "llamaServerUrl": "http://192.168.1.101:8080",
  "compaction": { "enabled": true, "keepRecentTokens": 20000 }
}
```

Extension settings and `compaction.keepRecentTokens` live here too, alongside
pi's own settings. The portal patches single keys rather than replacing the file
so edits never erase your `packages` list.

`HOME` on the data volume is load-bearing. Pointing it back at the container
filesystem causes every image rebuild to silently wipe installed pi packages.

## Portal settings

Stored in SQLite (`settings` table) and edited in **Settings → General**. Saving
an empty string for `provider`, `model`, or `thinkingLevel` **deletes** the row
rather than storing a blank, handing control back to environment overrides and
pi's `settings.json`.

`GET /api/settings` separates the three layers plus pi's compaction config:

```json
{
  "settings": { "provider": "llama-server=…", "model": "qwen36-35b-a3b-mtp", "thinkingLevel": "high" },
  "stored":   {},
  "defaults": { "provider": "llama-server=…", "model": "qwen36-35b-a3b-mtp", "thinkingLevel": "high" },
  "compaction": { "enabled": true, "keepRecentTokens": 20000 }
}
```

When `stored` is empty and `settings` matches `defaults`, everything is
inherited — nothing is pinned.
