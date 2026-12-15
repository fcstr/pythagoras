import { useCallback, useEffect, useRef, useState } from "react";
import {
  LuCheck,
  LuDownload,
  LuRefreshCw,
  LuSparkles,
  LuTriangleAlert,
  LuX,
} from "react-icons/lu";
import { api, type UpdaterStatus } from "../api";

const SEEN_VERSION_KEY = "pythagoras_seen_version";

/**
 * Floating bottom-right notification for live Pythagoras updates:
 *
 * 1. Shows progress while a live update/restart is in flight.
 * 2. When the backend finishes updating to a newer version than the bundle this
 *    tab booted with, prompts to refresh the page to load the new UI.
 * 3. Immediately after refreshing into a newer version, shows a brief
 *    auto-dismissing "Updated to vX.Y.Z" confirmation toast.
 * 4. If the persistent runner daemon is still running an older version,
 *    surfaces a one-click "Restart runner" action so new agent tools activate.
 */
export function UpdateToast({
  onOpenUpdates,
  suppressAvailable = false,
}: {
  onOpenUpdates: () => void;
  suppressAvailable?: boolean;
}) {
  const bootVersionRef = useRef<string | null>(null);
  const [status, setStatus] = useState<UpdaterStatus | null>(null);
  const [justUpdatedTo, setJustUpdatedTo] = useState<string | null>(null);
  const [dismissedVersion, setDismissedVersion] = useState<string | null>(null);
  const [dismissedAvailable, setDismissedAvailable] = useState<string | null>(null);
  const [dismissedRunner, setDismissedRunner] = useState(false);
  const [restartingRunner, setRestartingRunner] = useState(false);
  const [startingUpdate, setStartingUpdate] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [runnerError, setRunnerError] = useState<string | null>(null);

  const poll = useCallback(async () => {
    try {
      const next = await api.updaterStatus();
      setStatus(next);

      if (bootVersionRef.current === null) {
        bootVersionRef.current = next.currentVersion;
        try {
          const prevSeen = localStorage.getItem(SEEN_VERSION_KEY);
          if (
            prevSeen &&
            prevSeen !== next.currentVersion &&
            next.currentVersion !== "v0.0.0" &&
            next.currentVersion !== "dev"
          ) {
            setJustUpdatedTo(next.currentVersion);
          }
          localStorage.setItem(SEEN_VERSION_KEY, next.currentVersion);
        } catch {
          // Ignore storage errors (private mode).
        }
      }
      if (!next.runnerOutdated) {
        setRunnerError(null);
      }
    } catch {
      // Transient error during portal restart; next poll or SSE reconnect recovers.
    }
  }, []);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 20_000);
    const onWake = () => {
      if (document.visibilityState !== "hidden") void poll();
    };
    window.addEventListener("focus", onWake);
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("pythagoras-reconnected", onWake);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onWake);
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("pythagoras-reconnected", onWake);
    };
  }, [poll]);

  // Poll faster while an update/restart is actively running.
  useEffect(() => {
    if (!status) return;
    if (status.state !== "updating" && status.state !== "restarting") return;
    const fast = window.setInterval(() => {
      void poll();
    }, 2000);
    return () => window.clearInterval(fast);
  }, [status?.state, poll]);

  // Auto-dismiss the post-refresh "Updated to vX.Y.Z" confirmation after 8s.
  useEffect(() => {
    if (!justUpdatedTo) return;
    const t = window.setTimeout(() => setJustUpdatedTo(null), 8000);
    return () => window.clearTimeout(t);
  }, [justUpdatedTo]);

  const restartRunner = async (force = false) => {
    setRestartingRunner(true);
    setRunnerError(null);
    try {
      const res = await api.restartRunner(force);
      setStatus(res.status);
    } catch (e) {
      setRunnerError(e instanceof Error ? e.message : String(e));
    } finally {
      setRestartingRunner(false);
    }
  };

  const triggerUpdate = async (tag: string) => {
    setStartingUpdate(true);
    setActionError(null);
    try {
      const next = await api.applyUpdate(tag);
      setStatus(next);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setStartingUpdate(false);
    }
  };

  if (!status) return null;

  const updating = status.state === "updating" || status.state === "restarting";
  const serverVersionChanged =
    bootVersionRef.current !== null &&
    status.currentVersion !== bootVersionRef.current &&
    !updating;

  // 1. Live update / restart in flight
  if (updating) {
    const lastLine = status.progress[status.progress.length - 1];
    return (
      <div
        role="status"
        className="fixed bottom-4 right-4 z-50 flex max-w-sm items-start gap-2.5 rounded-xl border border-accent/35 bg-surface/95 px-3.5 py-2.5 text-xs shadow-pop backdrop-blur"
      >
        <LuRefreshCw className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-accent" />
        <div className="min-w-0 flex-1">
          <p className="font-medium text-fg">
            {status.state === "restarting"
              ? "Restarting Pythagoras…"
              : `Updating Pythagoras${status.latestVersion ? ` to ${status.latestVersion}` : ""}…`}
          </p>
          {lastLine && (
            <p className="mt-0.5 truncate font-mono text-[11px] text-fg-faint">{lastLine}</p>
          )}
        </div>
      </div>
    );
  }

  // 2. Server updated while this tab stayed open -> prompt to reload
  if (serverVersionChanged && dismissedVersion !== status.currentVersion) {
    return (
      <div
        role="status"
        className="fixed bottom-4 right-4 z-50 flex max-w-sm items-start gap-2.5 rounded-xl border border-accent/40 bg-surface/95 px-3.5 py-3 text-xs shadow-pop backdrop-blur"
      >
        <LuSparkles className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <p className="font-medium text-fg">
            Pythagoras updated to <span className="font-mono">{status.currentVersion}</span>
          </p>
          <p className="mt-0.5 text-fg-muted">
            Refresh this tab to load the updated interface.
          </p>
          <div className="mt-2 flex items-center gap-2">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90"
            >
              <LuRefreshCw className="h-3 w-3" /> Refresh
            </button>
            <button
              type="button"
              onClick={onOpenUpdates}
              className="rounded-lg px-2 py-1 text-xs text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              Details
            </button>
          </div>
        </div>
        <button
          type="button"
          aria-label="Dismiss update notification"
          onClick={() => setDismissedVersion(status.currentVersion)}
          className="rounded p-0.5 text-fg-subtle hover:bg-fg/10 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  // 3. Stale runner daemon warning (even after UI refresh)
  if (status.runnerOutdated && !dismissedRunner) {
    const hasBusy = (status.busySessions ?? 0) > 0;
    return (
      <div
        role="status"
        className="fixed bottom-4 right-4 z-50 flex max-w-sm items-start gap-2.5 rounded-xl border border-warn/40 bg-surface/95 px-3.5 py-3 text-xs shadow-pop backdrop-blur"
      >
        <LuTriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
        <div className="min-w-0 flex-1">
          <p className="font-medium text-fg">
            Runner daemon is outdated ({status.runnerVersion ?? "legacy"} → {status.currentVersion})
          </p>
          <p className="mt-0.5 text-fg-muted">
            Restart the runner so new chats pick up updated agent tools and extensions.
          </p>
          {runnerError && <p className="mt-1 text-[11px] text-danger">{runnerError}</p>}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={restartingRunner}
              onClick={() => void restartRunner(false)}
              className="inline-flex items-center gap-1 rounded-lg bg-warn/15 px-2.5 py-1 text-xs font-medium text-warn ring-1 ring-inset ring-warn/30 hover:bg-warn/25 disabled:opacity-40"
            >
              <LuRefreshCw className={`h-3 w-3 ${restartingRunner ? "animate-spin" : ""}`} />
              {restartingRunner ? "Restarting…" : "Restart runner"}
            </button>
            {(hasBusy || runnerError) && (
              <button
                type="button"
                disabled={restartingRunner}
                onClick={() => void restartRunner(true)}
                className="rounded-lg border border-danger/35 px-2 py-1 text-xs text-danger hover:bg-danger/10 disabled:opacity-40"
              >
                Force restart
              </button>
            )}
          </div>
        </div>
        <button
          type="button"
          aria-label="Dismiss runner notice"
          onClick={() => setDismissedRunner(true)}
          className="rounded p-0.5 text-fg-subtle hover:bg-fg/10 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  // 4. Newer release available (when auto-apply is off and Settings → Updates is not already open)
  if (
    !suppressAvailable &&
    status.updateAvailable &&
    status.latestVersion &&
    dismissedAvailable !== status.latestVersion
  ) {
    const tag = status.latestVersion;
    const canApply = status.mode !== "notify";
    return (
      <div
        role="status"
        className="fixed bottom-4 right-4 z-50 flex max-w-sm items-start gap-2.5 rounded-xl border border-accent/35 bg-surface/95 px-3.5 py-3 text-xs shadow-pop backdrop-blur"
      >
        <LuDownload className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <p className="font-medium text-fg">
            <span className="font-mono">{tag}</span> available
          </p>
          <p className="mt-0.5 text-fg-muted">
            {status.liveUpdateSafe
              ? "Ready to install with zero downtime — active chats stay running."
              : "A newer version of Pythagoras is ready."}
          </p>
          {actionError && <p className="mt-1 text-[11px] text-danger">{actionError}</p>}
          <div className="mt-2 flex items-center gap-2">
            {canApply && (
              <button
                type="button"
                disabled={startingUpdate}
                onClick={() => void triggerUpdate(tag)}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
              >
                <LuDownload className="h-3 w-3" />
                {startingUpdate ? "Starting…" : "Update"}
              </button>
            )}
            <button
              type="button"
              onClick={onOpenUpdates}
              className="rounded-lg px-2 py-1 text-xs text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              Details
            </button>
          </div>
        </div>
        <button
          type="button"
          aria-label="Dismiss available update notification"
          onClick={() => setDismissedAvailable(tag)}
          className="rounded p-0.5 text-fg-subtle hover:bg-fg/10 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  // 5. Post-refresh confirmation toast
  if (justUpdatedTo) {
    return (
      <div
        role="status"
        className="fixed bottom-4 right-4 z-50 flex max-w-xs items-center gap-2.5 rounded-xl border border-ok/35 bg-surface/95 px-3.5 py-2.5 text-xs shadow-pop backdrop-blur"
      >
        <LuCheck className="h-4 w-4 shrink-0 text-ok" />
        <span className="min-w-0 flex-1 text-fg">
          Updated to <span className="font-mono font-medium">{justUpdatedTo}</span>
        </span>
        <button
          type="button"
          aria-label="Dismiss"
          onClick={() => setJustUpdatedTo(null)}
          className="rounded p-0.5 text-fg-subtle hover:bg-fg/10 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  return null;
}
