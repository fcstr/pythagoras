import { useCallback, useEffect, useState } from "react";
import {
  LuCheck,
  LuCheckCheck,
  LuExternalLink,
  LuHeartPulse,
  LuPlay,
  LuRefreshCw,
  LuTrash2,
} from "react-icons/lu";
import { api, type ActivityNote, type Agent, type AgentSetup as Setup } from "../api";
import { when } from "../time";

const INTERVALS: { label: string; value: number }[] = [
  { label: "Off", value: 0 },
  { label: "Every 15 minutes", value: 15 },
  { label: "Every 30 minutes", value: 30 },
  { label: "Every hour", value: 60 },
  { label: "Every 3 hours", value: 180 },
  { label: "Every 6 hours", value: 360 },
  { label: "Every 12 hours", value: 720 },
  { label: "Daily", value: 1440 },
  { label: "Weekly", value: 10080 },
];

const inputCls =
  "rounded-lg border border-line bg-raised/60 px-3 py-1.5 text-sm outline-none transition placeholder:text-fg-faint focus:border-accent/60";

export function AgentHeartbeat({
  agent,
  setup,
  onAgentUpdated,
  onSetupUpdated,
  onOpenSession,
}: {
  agent: Agent;
  setup: Setup | null;
  onAgentUpdated: (agent: Agent) => void;
  onSetupUpdated: (setup: Setup) => void;
  onOpenSession: (sessionId: string) => void;
}) {
  const [minutes, setMinutes] = useState<number>(agent.heartbeat.minutes ?? 0);
  const [quietStart, setQuietStart] = useState(agent.heartbeat.quietStart || "");
  const [quietEnd, setQuietEnd] = useState(agent.heartbeat.quietEnd || "");
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [savedSchedule, setSavedSchedule] = useState(false);

  const watchFile = setup?.files.find((f) => f.name === "WATCH.md");
  const [watchDraft, setWatchDraft] = useState(watchFile?.content ?? "");
  const [savingWatch, setSavingWatch] = useState(false);
  const [savedWatch, setSavedWatch] = useState(false);

  const [running, setRunning] = useState(agent.heartbeat.running);
  const [notes, setNotes] = useState<ActivityNote[]>([]);
  const [unread, setUnread] = useState(agent.unreadNotes);
  const [loadingNotes, setLoadingNotes] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setMinutes(agent.heartbeat.minutes ?? 0);
    setQuietStart(agent.heartbeat.quietStart || "");
    setQuietEnd(agent.heartbeat.quietEnd || "");
    setRunning(agent.heartbeat.running);
  }, [agent.id, agent.heartbeat.minutes, agent.heartbeat.quietStart, agent.heartbeat.quietEnd, agent.heartbeat.running]);

  useEffect(() => {
    setWatchDraft(watchFile?.content ?? "");
  }, [agent.id, watchFile?.content]);

  const loadNotes = useCallback(() => {
    api
      .agentActivity(agent.id)
      .then((r) => {
        setNotes(r.notes);
        setUnread(r.unread);
      })
      .catch(() => {})
      .finally(() => setLoadingNotes(false));
  }, [agent.id]);

  useEffect(() => {
    setLoadingNotes(true);
    loadNotes();
    const t = setInterval(loadNotes, 10_000);
    return () => clearInterval(t);
  }, [loadNotes]);

  const scheduleDirty =
    minutes !== (agent.heartbeat.minutes ?? 0) ||
    quietStart.trim() !== (agent.heartbeat.quietStart || "") ||
    quietEnd.trim() !== (agent.heartbeat.quietEnd || "");

  const saveSchedule = async () => {
    setSavingSchedule(true);
    setError(null);
    try {
      const updated = await api.setAgentHeartbeat(agent.id, {
        minutes: minutes || null,
        quietStart: quietStart.trim(),
        quietEnd: quietEnd.trim(),
      });
      onAgentUpdated(updated);
      setSavedSchedule(true);
      setTimeout(() => setSavedSchedule(false), 2000);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingSchedule(false);
    }
  };

  const saveWatch = async () => {
    setSavingWatch(true);
    setError(null);
    try {
      const nextSetup = await api.saveAgentFile("WATCH.md", watchDraft, agent.id);
      onSetupUpdated(nextSetup);
      setSavedWatch(true);
      setTimeout(() => setSavedWatch(false), 2000);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingWatch(false);
    }
  };

  const lookNow = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await api.runAgentHeartbeat(agent.id);
      onAgentUpdated(res.agent);
      loadNotes();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  };

  const markAllRead = async () => {
    setError(null);
    try {
      await api.markActivityRead(agent.id);
      setUnread(0);
      setNotes((prev) =>
        prev.map((n) => (n.read_at ? n : { ...n, read_at: new Date().toISOString() })),
      );
      onAgentUpdated({ ...agent, unreadNotes: 0 });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const markRead = async (noteId: string) => {
    try {
      const r = await api.markActivityNoteRead(agent.id, noteId);
      setUnread(r.unread);
      setNotes((prev) =>
        prev.map((n) => (n.id === noteId ? { ...n, read_at: new Date().toISOString() } : n)),
      );
      onAgentUpdated({ ...agent, unreadNotes: r.unread });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const removeNote = async (noteId: string) => {
    try {
      const r = await api.deleteActivityNote(agent.id, noteId);
      setUnread(r.unread);
      setNotes((prev) => prev.filter((n) => n.id !== noteId));
      onAgentUpdated({ ...agent, unreadNotes: r.unread });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const isPreset = INTERVALS.some((i) => i.value === minutes);

  return (
    <div className="mt-5 space-y-5">
      {error && (
        <p className="rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>
      )}

      {/* Heartbeat schedule */}
      <section className="rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="flex items-center gap-1.5 text-sm font-medium text-fg">
              <LuHeartPulse className="h-4 w-4 text-accent" />
              Heartbeat schedule
            </h3>
            <p className="mt-0.5 text-xs text-fg-muted">
              Periodically wakes {agent.name} in read-only mode to inspect what is listed in{" "}
              <code>WATCH.md</code>, waiting whenever any chat is active.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void lookNow()}
            disabled={running}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent/20 disabled:opacity-40"
          >
            {running ? (
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <LuPlay className="h-3.5 w-3.5" />
            )}
            {running ? "Looking…" : "Look now"}
          </button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <label className="block text-xs text-fg-muted">
            Interval
            <select
              value={isPreset ? minutes : -1}
              onChange={(e) => {
                const v = Number(e.target.value);
                setMinutes(v >= 0 ? v : Math.max(15, minutes || 60));
              }}
              className={`${inputCls} mt-1 w-full`}
            >
              {INTERVALS.map((opt) => (
                <option key={opt.value} value={opt.value} className="bg-surface text-fg">
                  {opt.label}
                </option>
              ))}
              {!isPreset && (
                <option value={-1} className="bg-surface text-fg">
                  Custom ({minutes} min)
                </option>
              )}
            </select>
          </label>

          <label className="block text-xs text-fg-muted">
            Quiet hours start <span className="text-fg-faint">(HH:MM)</span>
            <input
              value={quietStart}
              onChange={(e) => setQuietStart(e.target.value)}
              placeholder="22:00"
              className={`${inputCls} mt-1 w-full font-mono`}
            />
          </label>

          <label className="block text-xs text-fg-muted">
            Quiet hours end <span className="text-fg-faint">(HH:MM)</span>
            <input
              value={quietEnd}
              onChange={(e) => setQuietEnd(e.target.value)}
              placeholder="07:00"
              className={`${inputCls} mt-1 w-full font-mono`}
            />
          </label>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => void saveSchedule()}
            disabled={savingSchedule || !scheduleDirty}
            className="inline-flex items-center gap-1.5 rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg hover:bg-fg/10 disabled:opacity-40"
          >
            {savingSchedule ? (
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
            ) : savedSchedule ? (
              <LuCheck className="h-3.5 w-3.5 text-ok" />
            ) : null}
            {savedSchedule ? "Saved" : "Save schedule"}
          </button>

          {(agent.heartbeat.status || agent.heartbeat.lastAt) && (
            <span className="text-xs text-fg-faint">
              {agent.heartbeat.status ? agent.heartbeat.status : "Idle"}
              {agent.heartbeat.lastAt ? ` · last ${when(agent.heartbeat.lastAt)}` : ""}
            </span>
          )}
        </div>
      </section>

      {/* WATCH.md editor */}
      <section className="rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-medium text-fg">WATCH.md</h3>
            <p className="text-xs text-fg-muted">
              What {agent.name} checks during each heartbeat. Leave blank to disable looks.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void saveWatch()}
            disabled={savingWatch || watchDraft === (watchFile?.content ?? "")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg hover:bg-fg/10 disabled:opacity-40"
          >
            {savingWatch ? (
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
            ) : savedWatch ? (
              <LuCheck className="h-3.5 w-3.5 text-ok" />
            ) : null}
            {savedWatch ? "Saved" : "Save WATCH.md"}
          </button>
        </div>
        <textarea
          value={watchDraft}
          onChange={(e) => setWatchDraft(e.target.value)}
          rows={6}
          spellCheck={false}
          placeholder="- Check open CI failures or TODOs in active projects&#10;- Flag anything urgent in Activity notes"
          className="mt-2.5 w-full resize-y rounded-lg border border-line bg-canvas/60 px-3 py-2 font-mono text-xs leading-relaxed outline-none placeholder:text-fg-faint focus:border-accent/60"
        />
      </section>

      {/* Activity notes */}
      <section>
        <div className="flex items-center justify-between gap-2 px-1">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-fg-faint">
            Activity notes {unread > 0 ? `(${unread} unread)` : ""}
          </h3>
          {unread > 0 && (
            <button
              type="button"
              onClick={() => void markAllRead()}
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-fg-subtle hover:bg-fg/5 hover:text-fg"
            >
              <LuCheckCheck className="h-3.5 w-3.5" /> Mark all read
            </button>
          )}
        </div>

        {loadingNotes ? (
          <p className="py-8 text-center text-xs text-fg-subtle">Loading activity…</p>
        ) : notes.length === 0 ? (
          <div className="mt-2 rounded-xl border border-dashed border-line px-4 py-8 text-center">
            <p className="text-sm text-fg-muted">No activity notes yet.</p>
            <p className="mx-auto mt-1 max-w-md text-xs text-fg-faint">
              When {agent.name} spots something worth your attention during a heartbeat look, it
              posts a note here.
            </p>
          </div>
        ) : (
          <ul className="mt-2 space-y-2">
            {notes.map((n) => {
              const isUnread = !n.read_at;
              return (
                <li
                  key={n.id}
                  className={`rounded-xl border px-3.5 py-3 transition ${
                    isUnread
                      ? "border-accent/35 bg-accent/[0.06]"
                      : "border-line bg-raised/40"
                  }`}
                >
                  <div className="flex items-start gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        {isUnread && <span className="h-2 w-2 shrink-0 rounded-full bg-accent" />}
                        <p className="truncate text-sm font-medium text-fg">{n.title}</p>
                        <span className="ml-auto shrink-0 text-[11px] text-fg-faint">
                          {when(n.at)}
                        </span>
                      </div>
                      {n.detail && (
                        <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-fg-muted">
                          {n.detail}
                        </p>
                      )}
                    </div>
                  </div>
                  <div className="mt-2 flex items-center justify-end gap-1">
                    {n.session_id && (
                      <button
                        type="button"
                        onClick={() => onOpenSession(n.session_id!)}
                        className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-fg-subtle hover:bg-fg/5 hover:text-accent"
                      >
                        <LuExternalLink className="h-3 w-3" /> Open look
                      </button>
                    )}
                    {isUnread && (
                      <button
                        type="button"
                        onClick={() => void markRead(n.id)}
                        className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-fg-subtle hover:bg-fg/5 hover:text-fg"
                      >
                        <LuCheck className="h-3 w-3" /> Mark read
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void removeNote(n.id)}
                      className="rounded p-1 text-fg-subtle hover:bg-fg/5 hover:text-danger"
                      title="Delete note"
                    >
                      <LuTrash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
