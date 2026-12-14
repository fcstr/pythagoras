# Live updates & persistent runner

Pythagoras separates the web portal from the running `pi` processes so updating
or restarting the portal does not interrupt active agent runs.

## The persistent runner daemon

`python3 -m pythagoras.runner` runs as a detached process (or sidecar container
in Docker Compose) and communicates with the web portal over a Unix domain
socket (`/data/run/runner.sock` by default) using newline-delimited JSON.

- The runner owns every `pi --mode rpc` child process.
- Every durable event `pi` emits is appended directly to SQLite (WAL mode) by
  the runner and broadcast live to any connected web portal.
- When the web portal restarts, `SessionManager.attach_runner()` reconnects to
  the socket and adopts every running session without stopping it.
- Reconnecting browsers pass `?since=<seq>` to replay anything written while the
  portal was restarting, then resume tailing live.

When running directly from source (`python3 -m pythagoras`), the portal
auto-starts a detached runner process unless `RUNNER_AUTOSTART=0` or
`RUNNER_MODE=inprocess`. In `docker-compose.yml` and
`docker-compose.portainer.yml`, the runner runs as its own sidecar container
(`pythagoras-runner`) with `RUNNER_AUTOSTART=0` on the portal container.

## Git-tag auto-updater

Open **Settings → Updates** to check for newer `v*` semver release tags, view
live runner safety status, configure background update policy, or apply a
release immediately.

<ArchifyDiagram
  name="live-update-flow"
  alt="Git-tag live auto-updater workflow across git, docker, and notify modes with automatic rollback and runner reattachment"
  caption="Auto-detected update flow: git checkout, Docker registry container swap with healthcheck, or notify-only fallback."
/>

### Auto-detected update modes

Pythagoras selects its update strategy automatically at runtime:

| Mode | Detected when | How an update is applied |
| --- | --- | --- |
| `git` | Running from a git checkout (`.git` present) | Verifies a clean working tree, fetches tags, checks out the target tag, runs `npm ci` only when npm manifests changed beyond a version bump, rebuilds `web/dist` when `web/` changed, and restarts only the portal via `os.execv`. Frontend-only updates skip the restart completely. |
| `docker` | Running in Docker from a registry image (such as `ghcr.io/fcstr/pythagoras`) with `/var/run/docker.sock` mounted | Pulls the matching semver image tag and launches an ephemeral helper container (`python3 -m pythagoras.updater --replace-container`) that stops and renames the old portal container, starts the new one, and verifies `/api/auth/status` within 30 seconds. The `pythagoras-runner` sidecar is untouched. |
| `notify` | Local `docker compose build` or no Docker socket | Checks for new `v*` tags and displays manual host update instructions (`git pull && docker compose up -d --build`) in the UI. |

### Rollback guarantees

- **Git mode:** if `npm ci` or `npm run build -w @pythagoras/web` fails, the
  updater checks out the previous commit SHA and reports the error without
  restarting.
- **Docker mode:** if creating, starting, or healthchecking the new portal
  container fails, the helper removes the failed container, renames the backup
  container back to `PORTAL_CONTAINER_NAME`, and restarts it.

### Policy settings

All updater settings persist in SQLite (`settings` table) and can be changed in
**Settings → Updates** or via `PATCH /api/updater/config`:

| Setting | Default | Meaning |
| --- | --- | --- |
| Background checks | Enabled | Periodically polls `git ls-remote` or the GitHub tags API for new `v*` tags. |
| Check interval | `360` minutes | Minutes between checks (`5`–`10080`). |
| Auto-apply updates | Off | Automatically applies a new tag in `git` or `docker` mode. When running without the persistent runner (`liveUpdateSafe: false`), auto-apply waits until zero sessions are active. |
| Include prereleases | Off | Include tags with prerelease suffixes such as `v0.2.0-rc.1`. |
| Repository | Auto-detected (`fcstr/pythagoras`) | Override the GitHub `owner/repo` slug (`UPDATE_REPO` env var also sets the default). |

Set `GITHUB_TOKEN` if your deployment checks the GitHub API frequently or tracks
a private repository. See [Configuration](/reference/configuration#updates-and-runner)
and [HTTP API](/reference/api#live-auto-updater).
