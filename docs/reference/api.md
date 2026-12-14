# HTTP API

Everything the web UI does goes through this API, so anything the UI can do you
can script.

All routes live under `/api`. Everything except `/api/auth/status` and
`/api/auth/login` requires the login cookie (when `PORTAL_PASSWORD` is set).

```bash
curl -s -c jar -X POST http://127.0.0.1:4100/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"password":"…"}'

curl -s -b jar http://127.0.0.1:4100/api/sessions
```

## Auth

| Endpoint | Description |
| --- | --- |
| `GET /api/auth/status` | `{ authRequired, authed }` |
| `POST /api/auth/login` | `{ password }` → sets the HMAC `HttpOnly` auth cookie |

## Workspaces

| Endpoint | Description |
| --- | --- |
| `GET /api/workspaces` | `{ root, workspaces: [{ name, path, isGit }] }` |
| `POST /api/workspaces` | `{ name }` → creates a slugified directory under `WORKSPACE_ROOT` |

## Sessions

| Endpoint | Description |
| --- | --- |
| `GET /api/sessions` | `{ sessions, executor }` — task sessions, pinned first then most recent |
| `POST /api/sessions` | `{ workspace, title? }` — create a task session inside `WORKSPACE_ROOT` |
| `GET /api/sessions/:id` | Single session |
| `PATCH /api/sessions/:id` | `{ title?, pinned? }` |
| `DELETE /api/sessions/:id` | Stops `pi` if running, then deletes the session and its events |

A session object:

```json
{
  "id": "12_A1zVAa2rk",
  "title": "test-project",
  "workspace": "/workspaces/test-project",
  "executor": "host",
  "status": "idle",
  "pinned": false,
  "live": true,
  "created_at": "…",
  "updated_at": "…",
  "last_error": null
}
```

`status` is one of `idle`, `running`, `error`, `interrupted`. `live` reports
whether a `pi` process is currently up for that session — an idle session can
still be live.

## Agent sessions & setup

| Endpoint | Description |
| --- | --- |
| `GET /api/agent/sessions` | `{ agentHome, sessions }` — conversations reached through channels or the Agent tab |
| `POST /api/agent/sessions` | `{ title? }` — start a new browser-owned agent conversation (slug `browser`) |
| `GET /api/agent/setup` | `{ home, initialised, files }` — status and contents of `SOUL.md`, `PrimaryUser.md`, `MEMORY.md` |
| `POST /api/agent/setup` | `{ agentName, userName, vibe?, principles?, userAbout?, userPrefers? }` — run initial setup wizard |
| `PUT /api/agent/files/:name` | `{ content }` — update `SOUL.md`, `PrimaryUser.md`, or `MEMORY.md` |

## Prompting & event stream

| Endpoint | Description |
| --- | --- |
| `POST /api/sessions/:id/prompt` | `{ message, voice? }` — accepted immediately (`{ ok: true, status: "running" }`); runs asynchronously |
| `POST /api/sessions/:id/abort` | Abort the active turn |
| `POST /api/sessions/:id/ui-response` | `{ id, value?, cancelled? }` — answer an active extension UI dialog |
| `GET /api/sessions/:id/events?since=<seq>` | SSE replay-then-tail stream |
| `GET /api/sessions/:id/events/before?before=<seq>&limit=<n>` | Paginate older events backwards (default `1200`, max `3000`); returns `{ events, more }` |

Messages matching a server-side portal builtin (`/compact`, `/session`,
`/export`, `/reload`) are handled without reaching the model — see
[Slash commands](/guide/commands).

Each SSE data frame carries one event:

```json
{ "seq": 78, "type": "portal_notice", "at": 1734123456000, "payload": { "text": "…" } }
```

On connect, the server sends `event: live-reset`, replays events after `since`
(or the latest `1200` events when `since=0`), sends `event: caught-up` with the
replayed `seq`, and then streams live events with 25-second keepalive pings.

::: warning Negative seq
Live-only events (`extension_ui_request`, `extension_ui_cancel`, `queue_update`,
`portal_prefill`) carry a negative `seq`. They are never persisted and must not
advance your reconnect cursor. Ignore `seq <= 0` when tracking position.
:::

## Session config

| Endpoint | Description |
| --- | --- |
| `GET /api/sessions/:id/config` | Returns live state/models/stats if `pi` is running, or offline stored defaults (`live: false`) **without** launching `pi` |
| `GET /api/sessions/:id/models` | Lazily launches `pi` if offline and returns `{ live, state, thinking, models, stats }` |
| `POST /api/sessions/:id/config` | `{ provider?, modelId?, thinkingLevel?, autoCompaction?, autoRetry? }` → `{ ok, applied, state }` |
| `POST /api/sessions/:id/compact` | Trigger manual compaction |
| `GET /api/sessions/:id/commands` | Builtin commands plus extension/prompt/skill commands from `pi` |

`POST /api/sessions/:id/config` persists only the fields listed in `applied`
using pi's resolved state (so coerced thinking levels are saved accurately).

## Canvases

| Endpoint | Description |
| --- | --- |
| `GET /api/sessions/:sessionId/canvases` | List temporary and stored canvases for a session |
| `GET /api/sessions/:sessionId/canvases/events` | SSE stream of live canvas snapshots and streamed writes |
| `POST /api/sessions/:sessionId/canvases` | `{ title }` — create a new temporary canvas |
| `POST /api/sessions/:sessionId/canvases/:id/persist` | Persist a temporary canvas to SQLite |
| `PUT /api/sessions/:sessionId/canvases/:id` | `{ revision, title, content }` — optimistic-concurrency edit (`409` on conflict) |
| `DELETE /api/sessions/:sessionId/canvases/:id` | `{ revision }` — delete a canvas (`409` on revision conflict) |

## Portal settings

| Endpoint | Description |
| --- | --- |
| `GET /api/settings` | `{ settings, stored, defaults, piSettingsPath, compaction, compactionDefaults, executor, workspaceRoot }` |
| `PUT /api/settings` | Update `{ provider?, model?, thinkingLevel? }` **or** `{ keepRecentTokens }` (saved separately because they live in SQLite vs `settings.json`) |

Empty strings for `provider`, `model`, or `thinkingLevel` clear the stored
override. `keepRecentTokens` accepts `1000`–`500000` and refreshes open sessions.

## pi extensions & packages

| Endpoint | Description |
| --- | --- |
| `GET /api/packages` | Raw `pi list` output |
| `POST /api/packages` | `{ spec }` — install a pi package |
| `DELETE /api/packages` | `{ spec }` — remove a pi package |
| `POST /api/packages/update` | Update all installed pi packages |
| `GET /api/extensions` | Parsed packages with recovered configuration keys |
| `PUT /api/extensions/settings` | `{ key, value }` — empty value removes the key from `settings.json` |
| `GET /api/pi-settings` | Raw `settings.json` |
| `PUT /api/pi-settings` | `{ content }` — validated as JSON before writing |

## Skills

| Endpoint | Description |
| --- | --- |
| `GET /api/skills` | `{ root, skills, diagnostics }` — built-in, user, disabled, and broken skills |
| `POST /api/skills` | `{ name, description, body? }` — create a new local skill |
| `POST /api/skills/preview-import` | `{ spec }` — preview skills available in a Git repository |
| `POST /api/skills/import` | `{ spec, overwrite?, only? }` — import skills from Git |
| `POST /api/skills/:name/enabled` | `{ enabled: boolean }` — toggle a local skill on or off |
| `POST /api/skills/:name/update` | Re-fetch an imported skill from its recorded source |
| `PUT /api/skills/:name` | `{ content }` — edit a local skill's `SKILL.md` |
| `DELETE /api/skills/:name` | Delete a local skill |

## MCP servers

| Endpoint | Description |
| --- | --- |
| `GET /api/mcp` | `{ path, exists, adapterInstalled, adapterSpec, servers, settings, raw, parseError }` |
| `PUT /api/mcp/servers/:name` | `{ entry, from? }` — create, update, or rename an MCP server entry |
| `DELETE /api/mcp/servers/:name` | Remove an MCP server entry |
| `PUT /api/mcp/settings` | `{ settings }` — update adapter-wide `settings` object in `mcp.json` |
| `POST /api/mcp/import` | `{ text }` — merge pasted JSON (full config, `mcpServers` map, or single server) |
| `PUT /api/mcp/raw` | `{ content }` — directly save validated `mcp.json` |

## Channels

| Endpoint | Description |
| --- | --- |
| `GET /api/channels` | `{ channels, kinds, broken, agentHome, channelsDir }` |
| `POST /api/channels` | `{ kind, name, config, slug? }` |
| `PATCH /api/channels/:id` | `{ name?, slug?, enabled?, config?, instructions?, relayProgress?, relayTools? }` |
| `DELETE /api/channels/:id` | Keeps conversations; pass `?sessions=delete` to remove them too |
| `POST /api/channel-packages` | `{ spec }` — install a third-party channel package |
| `DELETE /api/channel-packages/:name` | Uninstall a third-party package (refuses builtins) |

Secrets are never returned: channels include `secretsSet`, and sending a blank
secret preserves the stored value.

## Routines

| Endpoint | Description |
| --- | --- |
| `GET /api/routines` | List routines and run status |
| `POST /api/routines` | Create a cron or one-off (`run_at`) routine |
| `PATCH /api/routines/:id` | Update schedule, instructions, `enabled`, `fresh_session`, `guard`, or report destination |
| `DELETE /api/routines/:id` | Delete a routine |
| `POST /api/routines/:id/run` | Trigger a routine immediately |
| `POST /api/routines/preview` | Preview upcoming execution times for a cron expression |
| `GET /api/routines/:id/sessions` | List sessions owned by a routine |
| `GET /api/routines/report-targets` | Channels/conversations capable of receiving proactive reports |
| `PUT /api/routines/report-default` | Set or clear the portal-wide default report destination |

## People, tool rules & audit

| Endpoint | Description |
| --- | --- |
| `GET /api/people` | `{ people }` — roster of all seen channel identities |
| `PATCH /api/people/:key` | `{ role?, name?, notes? }` — `role` is `"primary"`, `"colleague"`, `"guest"`, or `"unknown"` (displayed as **Blocked** in the UI) |
| `DELETE /api/people/:key` | Forget a person from the roster |
| `GET /api/tool-rules` | `{ rules }` — standing `Allowed anyway` rules |
| `POST /api/tool-rules` | `{ role, tool, pattern, note?, personKey? }` — `role` is `"colleague"`, `"guest"`, or `"all"`; bare `"*"` is rejected |
| `DELETE /api/tool-rules/:id` | Delete a standing rule |
| `GET /api/audit?limit=200` | `{ entries }` — guard, stranger refusal, approval, and browser audit rows (max `1000`) |

## Browser add-on

| Endpoint | Description |
| --- | --- |
| `GET /api/browser` | Browser container/local status, pull progress, MCP connection, allowlist, and enabled sessions/routines |
| `POST /api/browser/install` | Pull and start the managed `pythagoras-browser` container (or local Chrome) |
| `POST /api/browser/start` | Start the installed browser |
| `POST /api/browser/stop` | Stop the browser while keeping its profile |
| `DELETE /api/browser/install` | Remove the browser container; pass `?profile=forget` to also erase the saved profile |
| `PUT /api/browser/config` | `{ user?, password?, port?, httpsPort? }` |
| `GET /api/browser/suggest-password` | Generate a random password for KasmVNC |
| `POST /api/browser/connect` | Write the pinned `@playwright/mcp@0.0.79` entry into `mcp.json` |
| `DELETE /api/browser/connect` | Remove the portal-managed browser MCP entry |
| `PUT /api/browser/allowlist` | `{ domains }` — newline-separated domain allowlist |
| `PUT /api/sessions/:id/browser` | `{ enabled: boolean }` — enable or disable browser access for a session (applied on next launch) |

The browser web UI (KasmVNC) is reverse-proxied under `/browser-ui`.

## Voice add-on

| Endpoint | Description |
| --- | --- |
| `GET /api/voice` | Voice settings, managed status, and active pipeline mode flags |
| `PUT /api/voice` | Save voice settings (enabled, endpoints, runtime, voice preset, language, guidance, lazy load, VAD) |
| `GET /api/voice/install` | Managed `pythagoras-voice` container status, readiness, and recent setup logs |
| `POST /api/voice/install` | Create and run the managed `pythagoras-voice` CUDA setup container |
| `POST /api/voice/start` | Start the existing managed voice container |
| `POST /api/voice/stop` | Stop voice processes to release VRAM |
| `POST /api/voice/connect` | Point voice settings at the running managed endpoints (`:8188` and `:7862`) |
| `GET /api/voice/presets` | List saved reference-clone and designed voice presets |
| `POST /api/voice/presets` | Create a new voice preset |
| `GET /api/voice/presets/:id/audio` | Stream a clone preset's reference audio (authenticated) |
| `DELETE /api/voice/presets/:id` | Delete a voice preset |
| `POST /api/sessions/:id/voice/connection` | `{ client, active }` — acquire or release a per-tab lazy VRAM lease |
| `POST /api/sessions/:id/voice/transcribe` | Binary 16 kHz mono WAV body → Whisper transcription JSON |
| `POST /api/sessions/:id/voice/speech` | Synthesize text via Breeze (streams 24 kHz PCM or buffered WAV) |

## Built-in terminal

| Endpoint | Description |
| --- | --- |
| `POST /api/terminal` | `{ sessionId?, cwd? }` — spawn an interactive PTY shell (`script`) |
| `GET /api/terminal/:id/stream` | SSE stream of terminal scrollback and live output |
| `POST /api/terminal/:id/input` | `{ data }` — write input bytes to the PTY |
| `POST /api/terminal/:id/resize` | `{ cols, rows }` — resize the PTY window |
| `DELETE /api/terminal/:id` | Terminate the PTY session |

## Live auto-updater

| Endpoint | Description |
| --- | --- |
| `GET /api/updater/status` | `{ state, mode, currentVersion, latestVersion, updateAvailable, availableTags, runnerConnected, liveUpdateSafe, activeSessions, lastCheckedAt, lastError, progress, config }` |
| `POST /api/updater/check` | Poll remote `v*` semver tags immediately and return updated status |
| `PATCH /api/updater/config` | `{ enabled?, autoApply?, intervalMinutes?, includePrerelease?, repo? }` |
| `POST /api/updater/apply` | `{ tag? }` — start an asynchronous update to `tag` (or `latestVersion`) |
