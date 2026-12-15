import { useEffect, useState } from "react";
import { LuCheck, LuDownload, LuRefreshCw, LuShieldCheck, LuTriangleAlert } from "react-icons/lu";
import { api, type UpdaterConfig, type UpdaterStatus } from "../api";

export function UpdatesPanel({ onError }: { onError: (msg: string | null) => void }) {
  const [status, setStatus] = useState<UpdaterStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [restartingRunner, setRestartingRunner] = useState(false);

  const load = async () => {
    try {
      const next = await api.updaterStatus();
      setStatus(next);
      onError(null);
      if (reconnecting) {
        if (next.state === "idle") {
          window.location.reload();
        } else if (next.state === "error") {
          setReconnecting(false);
        }
      }
    } catch (e) {
      if (reconnecting) return;
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  // Poll while an update or restart is in progress.
  useEffect(() => {
    if (!status) return;
    const busy = status.state === "updating" || status.state === "restarting" || reconnecting;
    if (!busy) return;
    const timer = window.setInterval(() => {
      void load();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [status?.state, reconnecting]);

  const checkNow = async () => {
    setChecking(true);
    onError(null);
    try {
      setStatus(await api.checkUpdates());
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setChecking(false);
    }
  };

  const applyUpdate = async (tag?: string) => {
    onError(null);
    try {
      const next = await api.applyUpdate(tag);
      setStatus(next);
      setReconnecting(true);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  };

  const restartRunner = async (force = false) => {
    setRestartingRunner(true);
    onError(null);
    try {
      const res = await api.restartRunner(force);
      setStatus(res.status);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setRestartingRunner(false);
    }
  };

  const saveConfig = async (patch: Partial<UpdaterConfig>) => {
    const prev = status;
    setStatus((cur) => (cur ? { ...cur, config: { ...cur.config, ...patch } } : cur));
    setSaving(true);
    onError(null);
    try {
      const res = await api.saveUpdaterConfig(patch);
      setStatus(res.status);
    } catch (e) {
      if (prev) setStatus(prev);
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  if (loading || !status) {
    return <p className="text-sm text-fg-subtle">Loading update status…</p>;
  }

  const busy = status.state === "updating" || status.state === "restarting";

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-line bg-surface-raised p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-fg-subtle">Version</p>
            <div className="mt-1 flex items-center gap-2">
              <span className="font-mono text-base font-semibold text-fg">
                {status.currentVersion}
              </span>
              {status.updateAvailable && status.latestVersion ? (
                <span className="rounded-full bg-accent/15 px-2 py-0.5 font-mono text-xs text-accent">
                  {status.latestVersion} available
                </span>
              ) : status.latestVersion ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-xs text-emerald-400">
                  <LuCheck className="h-3 w-3" /> Up to date
                </span>
              ) : null}
            </div>
            <p className="mt-1 text-xs text-fg-subtle">
              Mode: <span className="font-mono text-fg-muted">{status.mode}</span>
              {status.lastCheckedAt && (
                <> · Checked {new Date(status.lastCheckedAt).toLocaleString()}</>
              )}
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={checkNow}
              disabled={checking || busy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs font-medium text-fg-muted hover:bg-fg/5 hover:text-fg disabled:opacity-50"
            >
              <LuRefreshCw className={`h-3.5 w-3.5 ${checking ? "animate-spin" : ""}`} />
              Check now
            </button>
            {status.updateAvailable && status.latestVersion && status.mode !== "notify" && (
              <button
                onClick={() => applyUpdate(status.latestVersion!)}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                <LuDownload className="h-3.5 w-3.5" />
                {busy ? "Updating…" : `Update to ${status.latestVersion}`}
              </button>
            )}
          </div>
        </div>

        <div className="mt-3 flex items-start gap-2 rounded-lg border border-line/70 bg-surface px-3 py-2 text-xs">
          {status.liveUpdateSafe ? (
            <>
              <LuShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              <div className="min-w-0 flex-1 text-fg-muted">
                <span className="font-medium text-fg">Live updates enabled</span> —{" "}
                <code>pythagoras-runner</code>{" "}
                {status.runnerVersion && (
                  <span className="font-mono text-fg">({status.runnerVersion})</span>
                )}{" "}
                is connected ({status.activeSessions} active{" "}
                {status.activeSessions === 1 ? "session" : "sessions"}). Updating the web app keeps
                all running <code>pi</code> sessions alive.
              </div>
            </>
          ) : (
            <>
              <LuTriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
              <div className="text-fg-muted">
                <span className="font-medium text-fg">In-process runner</span> — updating the
                backend will restart the server and interrupt{" "}
                {status.activeSessions > 0
                  ? `${status.activeSessions} active session(s)`
                  : "any active sessions"}
                .
              </div>
            </>
          )}
        </div>

        {status.runnerOutdated && (
          <div className="mt-3 flex flex-wrap items-start justify-between gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
            <div className="min-w-0 flex-1">
              <span className="font-medium">
                Runner daemon is outdated ({status.runnerVersion ?? "legacy"} vs{" "}
                {status.currentVersion})
              </span>{" "}
              — restart it so newly launched chats load the latest extensions and fixes.
              {(status.busySessions ?? 0) > 0 && (
                <> ({status.busySessions} chat(s) currently running.)</>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                disabled={restartingRunner || busy}
                onClick={() => void restartRunner(false)}
                className="inline-flex items-center gap-1 rounded-md border border-warn/40 bg-surface px-2.5 py-1 text-xs font-medium text-fg hover:bg-raised disabled:opacity-40"
              >
                <LuRefreshCw className={`h-3 w-3 ${restartingRunner ? "animate-spin" : ""}`} />
                {restartingRunner ? "Restarting…" : "Restart runner"}
              </button>
              {(status.busySessions ?? 0) > 0 && (
                <button
                  type="button"
                  disabled={restartingRunner || busy}
                  onClick={() => void restartRunner(true)}
                  className="rounded-md border border-danger/40 px-2 py-1 text-xs text-danger hover:bg-danger/10 disabled:opacity-40"
                >
                  Force
                </button>
              )}
            </div>
          </div>
        )}

        {status.mode === "notify" && status.updateAvailable && (
          <p className="mt-3 text-xs text-fg-subtle">
            Local Docker build detected. Update from the host with:{" "}
            <code className="rounded bg-fg/5 px-1.5 py-0.5 text-fg">
              git pull && docker compose up -d --build
            </code>
          </p>
        )}

        {status.lastError && (
          <p className="mt-3 rounded-lg bg-red-500/10 px-3 py-2 text-xs text-red-400">
            {status.lastError}
          </p>
        )}

        {status.progress.length > 0 && (
          <pre className="mt-3 max-h-40 overflow-y-auto rounded-lg bg-surface p-2.5 font-mono text-[11px] text-fg-subtle">
            {status.progress.join("\n")}
          </pre>
        )}
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-fg-subtle">
          Auto-update policy
        </h3>

        <label className="flex items-center justify-between gap-3 rounded-lg border border-line bg-surface-raised px-3.5 py-2.5 text-sm">
          <div>
            <p className="font-medium text-fg">Check for new git tags automatically</p>
            <p className="text-xs text-fg-subtle">
              Polls for newer <code className="font-mono">v*</code> semver tags on a schedule.
            </p>
          </div>
          <input
            type="checkbox"
            checked={status.config.enabled}
            disabled={saving}
            onChange={(e) => saveConfig({ enabled: e.target.checked })}
            className="h-4 w-4 accent-accent"
          />
        </label>

        <label className="flex items-center justify-between gap-3 rounded-lg border border-line bg-surface-raised px-3.5 py-2.5 text-sm">
          <div>
            <p className="font-medium text-fg">Auto-apply updates</p>
            <p className="text-xs text-fg-subtle">
              Automatically install newer tags when live updates are enabled (or when idle).
            </p>
          </div>
          <input
            type="checkbox"
            checked={status.config.autoApply}
            disabled={saving || status.mode === "notify"}
            onChange={(e) => saveConfig({ autoApply: e.target.checked })}
            className="h-4 w-4 accent-accent"
          />
        </label>

        <label className="flex items-center justify-between gap-3 rounded-lg border border-line bg-surface-raised px-3.5 py-2.5 text-sm">
          <div>
            <p className="font-medium text-fg">Include prerelease tags</p>
            <p className="text-xs text-fg-subtle">
              Track tags like <code className="font-mono">v1.2.0-rc.1</code> in addition to stable
              releases.
            </p>
          </div>
          <input
            type="checkbox"
            checked={status.config.includePrerelease}
            disabled={saving}
            onChange={(e) => saveConfig({ includePrerelease: e.target.checked })}
            className="h-4 w-4 accent-accent"
          />
        </label>

        <div className="flex items-center justify-between gap-3 rounded-lg border border-line bg-surface-raised px-3.5 py-2.5 text-sm">
          <div>
            <p className="font-medium text-fg">Check interval (minutes)</p>
            <p className="text-xs text-fg-subtle">Minimum 5 minutes (default 360 = 6 hours).</p>
          </div>
          <input
            key={status.config.intervalMinutes}
            type="number"
            min={5}
            max={10080}
            defaultValue={status.config.intervalMinutes}
            disabled={saving}
            onBlur={(e) => {
              const v = parseInt(e.target.value, 10);
              if (Number.isFinite(v) && v >= 5 && v !== status.config.intervalMinutes) {
                void saveConfig({ intervalMinutes: v });
              }
            }}
            className="w-24 rounded-md border border-line bg-surface px-2.5 py-1 text-right font-mono text-xs text-fg"
          />
        </div>
      </section>
    </div>
  );
}
