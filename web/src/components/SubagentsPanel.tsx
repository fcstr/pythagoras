import { useState } from "react";
import {
  LuBot,
  LuExternalLink,
  LuGitFork,
  LuPlus,
  LuRefreshCw,
  LuSend,
  LuSquare,
} from "react-icons/lu";
import {
  api,
  type SubagentItem,
  type SubagentPool,
  type SubagentStatus,
} from "../api";
import type { PlaceAgent } from "../session-folders";
import { when } from "../time";

const STATUS_DOT: Record<SubagentStatus, string> = {
  queued: "bg-warn animate-pulse",
  running: "bg-accent animate-pulse",
  done: "bg-ok",
  stopped: "bg-fg-faint",
  error: "bg-danger",
};

const STATUS_BADGE: Record<SubagentStatus, string> = {
  queued: "bg-warn/15 text-warn",
  running: "bg-accent/15 text-accent",
  done: "bg-ok/15 text-ok",
  stopped: "bg-fg/10 text-fg-subtle",
  error: "bg-danger/15 text-danger",
};

export function SubagentsPanel({
  sessionId,
  items,
  pool,
  agents = [],
  onOpenChat,
  onRefresh,
  onClose,
}: {
  sessionId: string;
  items: SubagentItem[];
  pool: SubagentPool;
  agents?: readonly PlaceAgent[];
  onOpenChat: (id: string) => void;
  onRefresh: () => void;
  onClose: () => void;
}) {
  const [spawning, setSpawning] = useState(false);
  const [title, setTitle] = useState("");
  const [task, setTask] = useState("");
  const [agentId, setAgentId] = useState<string>(agents[0]?.id ?? "home");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  const dispatch = async () => {
    if (!task.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.spawnSubagent(sessionId, {
        task: task.trim(),
        title: title.trim() || undefined,
        agentId: agents.length > 1 ? agentId : undefined,
        background: true,
      });
      setTitle("");
      setTask("");
      setSpawning(false);
      onRefresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const steer = async (childId: string) => {
    const msg = (drafts[childId] || "").trim();
    if (!msg || busyId) return;
    setBusyId(childId);
    setError(null);
    try {
      await api.messageSubagent(sessionId, childId, msg);
      setDrafts((prev) => ({ ...prev, [childId]: "" }));
      onRefresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusyId(null);
    }
  };

  const stop = async (childId: string) => {
    if (busyId) return;
    setBusyId(childId);
    setError(null);
    try {
      await api.stopSubagent(sessionId, childId);
      onRefresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-surface">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <LuGitFork className="h-3.5 w-3.5 shrink-0 text-accent" />
        <span className="text-xs font-medium text-fg">Subagents</span>
        <span className="rounded bg-raised px-1.5 py-0.5 text-[10px] tabular-nums text-fg-subtle">
          {pool.running}/{pool.maxParallel} running
          {pool.queued > 0 ? ` · ${pool.queued} queued` : ""}
        </span>
        <button
          type="button"
          onClick={() => setSpawning((v) => !v)}
          title="Spawn a subagent worker"
          className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-accent hover:bg-accent/10"
        >
          <LuPlus className="h-3 w-3" /> Spawn
        </button>
        <button
          type="button"
          onClick={onRefresh}
          title="Refresh"
          className="rounded p-1 text-fg-faint hover:text-fg"
        >
          <LuRefreshCw className="h-3 w-3" />
        </button>
        <button
          type="button"
          onClick={onClose}
          title="Close panel"
          className="rounded px-1.5 py-0.5 text-[11px] text-fg-faint hover:text-fg"
        >
          ✕
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {error && (
          <p className="rounded-lg bg-danger/10 px-2.5 py-1.5 text-xs text-danger">{error}</p>
        )}

        {spawning && (
          <div className="space-y-2 rounded-xl border border-accent/30 bg-raised/60 p-3">
            <div className="flex items-center gap-2">
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Short label (optional)"
                className="min-w-0 flex-1 rounded-lg border border-line bg-canvas/70 px-2.5 py-1.5 text-xs outline-none placeholder:text-fg-faint focus:border-accent/60"
              />
              {agents.length > 1 && (
                <select
                  aria-label="Agent for subagent"
                  value={agentId}
                  onChange={(e) => setAgentId(e.target.value)}
                  className="max-w-[8rem] rounded-lg border border-line bg-canvas/70 px-2 py-1.5 text-xs text-fg-muted outline-none focus:border-accent/60"
                >
                  {agents.map((a) => (
                    <option key={a.id} value={a.id} className="bg-surface text-fg">
                      {a.name}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <textarea
              autoFocus
              value={task}
              onChange={(e) => setTask(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  void dispatch();
                }
              }}
              rows={3}
              placeholder="Self-contained task for this worker…"
              className="w-full resize-y rounded-lg border border-line bg-canvas/70 px-2.5 py-1.5 text-xs outline-none placeholder:text-fg-faint focus:border-accent/60"
            />
            <div className="flex items-center justify-end gap-1.5">
              <button
                type="button"
                onClick={() => setSpawning(false)}
                className="rounded-lg px-2.5 py-1 text-xs text-fg-muted hover:bg-fg/5"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void dispatch()}
                disabled={!task.trim() || submitting}
                className="inline-flex items-center gap-1 rounded-lg bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 hover:bg-accent/25 disabled:opacity-40"
              >
                {submitting ? (
                  <LuRefreshCw className="h-3 w-3 animate-spin" />
                ) : (
                  <LuPlus className="h-3 w-3" />
                )}
                Launch worker
              </button>
            </div>
          </div>
        )}

        {items.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line px-4 py-8 text-center">
            <p className="text-xs font-medium text-fg-muted">No subagents yet</p>
            <p className="mt-1 text-[11px] text-fg-faint">
              Ask the agent to delegate work in parallel, or click <strong>Spawn</strong> above to
              dispatch a worker manually.
            </p>
          </div>
        ) : (
          items.map((item) => {
            const active = item.status === "queued" || item.status === "running";
            const draft = drafts[item.id] ?? "";
            const isBusy = busyId === item.id;
            return (
              <div
                key={item.id}
                className="rounded-xl border border-line bg-raised/40 p-3 space-y-2"
              >
                <div className="flex items-start gap-2">
                  <span
                    className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${STATUS_DOT[item.status]}`}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => onOpenChat(item.id)}
                        className="truncate text-left text-xs font-medium text-fg hover:text-accent"
                        title="Open child chat transcript"
                      >
                        {item.title}
                      </button>
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${STATUS_BADGE[item.status]}`}
                      >
                        {item.status}
                      </span>
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10px] text-fg-faint">
                      <span className="inline-flex items-center gap-0.5">
                        <LuBot className="h-2.5 w-2.5" /> {item.agentName}
                      </span>
                      <span className="font-mono">{item.id}</span>
                      {item.updatedAt && <span>· {when(item.updatedAt)}</span>}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {active && (
                      <button
                        type="button"
                        onClick={() => void stop(item.id)}
                        disabled={isBusy}
                        title="Stop subagent"
                        className="rounded p-1 text-danger/80 hover:bg-danger/10 hover:text-danger disabled:opacity-40"
                      >
                        <LuSquare className="h-3 w-3" fill="currentColor" />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onOpenChat(item.id)}
                      title="Open child chat"
                      className="rounded p-1 text-fg-subtle hover:bg-fg/5 hover:text-accent"
                    >
                      <LuExternalLink className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                {item.error && (
                  <p className="rounded bg-danger/10 px-2 py-1 text-[11px] text-danger">
                    {item.error}
                  </p>
                )}
                {item.answer && (
                  <p className="line-clamp-3 whitespace-pre-wrap rounded bg-canvas/50 px-2 py-1.5 text-[11px] text-fg-muted">
                    {item.answer}
                  </p>
                )}

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void steer(item.id);
                  }}
                  className="flex items-center gap-1.5"
                >
                  <input
                    value={draft}
                    onChange={(e) =>
                      setDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))
                    }
                    placeholder={active ? "Steer while running…" : "Send follow-up to continue…"}
                    className="min-w-0 flex-1 rounded-lg border border-line bg-canvas/60 px-2 py-1 text-[11px] outline-none placeholder:text-fg-faint focus:border-accent/60"
                  />
                  <button
                    type="submit"
                    disabled={!draft.trim() || isBusy}
                    title={active ? "Steer subagent" : "Continue subagent"}
                    className="rounded-lg bg-fg/5 p-1.5 text-fg-muted hover:bg-accent/15 hover:text-accent disabled:opacity-30"
                  >
                    <LuSend className="h-3 w-3" />
                  </button>
                </form>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
