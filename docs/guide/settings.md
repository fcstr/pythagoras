# Settings

Settings open from the bottom of the sidebar, or `/settings`. Navigation runs
down the left edge: **General**, **Channels**, **People**, **Add-ons**,
**Skills**, **MCP**, **Extensions**, **Updates**, **Advanced**, plus a
dedicated page for every installed pi extension that exposes configuration.

There is no Session tab. Model, effort and context all live on the pills under
the composer, and a second copy here would be two places to keep in sync.

## General

Defaults for newly created sessions, compaction tuning, default routine report
destination, and read-only deployment facts — the executor, the workspace root,
and where pi's `settings.json` lives.

The session default fields show **only your explicit overrides**. Leave one
empty and it inherits, with the inherited value shown as the placeholder.
Clearing a field hands the setting back to pi; clicking the active effort level
again unsets it.

This matters more than it sounds. An earlier version prefilled each field with
the *resolved* value, so one click of Save pinned an inherited setting forever —
which is how a portal could end up permanently stuck on a model nobody chose.

**Compaction (`Keep recent`)** edits `compaction.keepRecentTokens` (`1,000`–`500,000`)
in pi's `settings.json` and pushes the updated setting to open sessions
immediately. **Routine reports** sets the portal-wide default channel
conversation for scheduled [routines](/guide/routines#reporting-back).

### Where a model comes from

Resolved in order, first match wins:

1. The session's own choice, from the pill under the composer
2. A portal override, saved here in General
3. `PI_PROVIDER` / `PI_MODEL` / `PI_THINKING_LEVEL` in the environment
4. `defaultProvider` / `defaultModel` / `defaultThinkingLevel` in pi's `settings.json`
5. Automatic fallback: `google` / `gemini-3.5-flash` when only a Gemini/Google key is set, otherwise `openrouter` with `medium` effort

Steps 4 and 5 are the point: an install configured through the pi CLI behaves
the same in the portal without being configured twice.

::: tip Soft RPC fallback for offline providers
`pi --mode rpc` is launched without `--provider`/`--model` CLI flags, and the
portal selects the requested model via RPC `set_model` immediately after boot.
If a local provider such as `llama-server` is temporarily offline, the session
falls back cleanly to an available model instead of crashing on startup.
:::

## Channels

Two-way links into the agent, and the packages that provide them. See
[Agent and channels](/channels/).

## People

The roster of everyone who has messaged a channel, their roles (`Primary`,
`Colleague`, `Guest`, `Blocked`), notes, and standing `Allowed anyway` tool
rules. See [People](/people/).

## Add-ons

One-click Docker installation, lifecycle controls, and configuration for
optional portal services — **Browser** and **Voice**. See
[Docker add-ons](/guide/add-ons).

## Skills

Manage procedures the agent loads on demand: create local skills, edit
`SKILL.md`, toggle local skills on or off, import skills from Git repositories,
and refresh imported skills from upstream. Built-in skills (such as
`skill-creator`) and package-provided skills appear read-only. See
[Extensions](/guide/extensions#built-in-and-custom-skills).

## MCP

Configure `mcp.json` servers via paste, structured form, or raw JSON editor.
See [MCP servers](/guide/mcp).

## Extensions

Install, update and remove pi packages, from npm, a git repository, a URL or a
local path. The list comes from the server's parsed view of `pi list`.

Any extension whose settings the server can recover gets its own page under
**Extension config** in the navigation, with a field per key.

::: warning Recovered, not declared
pi publishes no schema for extension settings — extensions simply read keys off
the settings object. The portal recovers them by reading the package source,
which is a heuristic: a key built dynamically at runtime will not appear. Use
Advanced to edit `settings.json` directly when that happens.
:::

## Updates

Check for newer `v*` semver release tags, verify whether `pythagoras-runner` is
connected for zero-downtime updates, configure automatic background checks and
auto-apply policy, or trigger a live update. See
[Live updates & persistent runner](/guide/updates).

## Advanced

pi's raw `settings.json`, edited in place. It is validated as JSON before
writing — a broken file stops every future session from starting, so an invalid
save is refused rather than accepted.
