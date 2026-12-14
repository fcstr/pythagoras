import { useEffect, useState } from "react";
import { LuCheck, LuRefreshCw } from "react-icons/lu";
import { api, type SubagentConfig, type SubagentPool } from "../api";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm outline-none transition placeholder:text-fg-faint focus:border-accent/60";

export function SubagentSettingsPanel({ onError }: { onError: (msg: string) => void }) {
  const [config, setConfig] = useState<SubagentConfig | null>(null);
  const [pool, setPool] = useState<SubagentPool | null>(null);
  const [draft, setDraft] = useState<SubagentConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api
      .subagentConfig()
      .then((r) => {
        setConfig(r.config);
        setDraft(r.config);
        setPool(r.pool);
      })
      .catch((e) => onError((e as Error).message));
  }, [onError]);

  if (!draft || !config) {
    return <p className="py-8 text-center text-sm text-fg-subtle">Loading…</p>;
  }

  const dirty =
    draft.enabled !== config.enabled ||
    draft.mode !== config.mode ||
    draft.maxParallel !== config.maxParallel ||
    draft.keepChats !== config.keepChats ||
    draft.model.trim() !== config.model;

  const save = async () => {
    setSaving(true);
    try {
      const r = await api.setSubagentConfig({
        ...draft,
        model: draft.model.trim() || "auto",
      });
      setConfig(r.config);
      setDraft(r.config);
      setPool(r.pool);
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-sm font-medium text-fg">Enable subagent swarm tools</p>
            <p className="text-xs text-fg-muted">
              Exposes <code>subagent</code> and <code>subagents</code> tools in top-level chats so
              agents can spawn, list, steer, and stop parallel child workers.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setDraft({ ...draft, enabled: !draft.enabled })}
            className={`relative h-5 w-9 shrink-0 rounded-full transition ${
              draft.enabled ? "bg-accent" : "bg-raised"
            }`}
          >
            <span
              className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
                draft.enabled ? "left-[1.125rem]" : "left-0.5"
              }`}
            />
          </button>
        </div>

        {pool && (
          <p className="mt-3 text-xs text-fg-faint">
            Active pool right now: <strong className="text-fg-muted">{pool.running}</strong> /{" "}
            {pool.maxParallel} running
            {pool.queued > 0 ? `, ${pool.queued} queued` : ""}.
          </p>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          <span className="text-xs text-fg-muted">Default execution mode</span>
          <select
            value={draft.mode}
            onChange={(e) =>
              setDraft({ ...draft, mode: e.target.value as "background" | "interrupt" })
            }
            className={`${inputCls} mt-1`}
          >
            <option value="background" className="bg-surface text-fg">
              Background (parallel swarm — returns immediately)
            </option>
            <option value="interrupt" className="bg-surface text-fg">
              Blocking (parent waits for subagent answer)
            </option>
          </select>
          <p className="mt-1 text-[11px] text-fg-faint">
            Agents can override per call with <code>background: true|false</code>.
          </p>
        </label>

        <label className="block">
          <span className="text-xs text-fg-muted">Max parallel subagents (1–16)</span>
          <input
            type="number"
            min={1}
            max={16}
            value={draft.maxParallel}
            onChange={(e) => {
              const n = Math.max(1, Math.min(16, Number(e.target.value) || 1));
              setDraft({ ...draft, maxParallel: n });
            }}
            className={`${inputCls} mt-1`}
          />
          <p className="mt-1 text-[11px] text-fg-faint">
            Use 1 for a single local GPU; raise for cloud providers or multi-worker swarms.
          </p>
        </label>
      </div>

      <label className="block">
        <span className="text-xs text-fg-muted">Default subagent model</span>
        <input
          value={draft.model}
          onChange={(e) => setDraft({ ...draft, model: e.target.value })}
          placeholder="auto (inherit parent chat's model) or provider/modelId"
          className={`${inputCls} mt-1 font-mono text-xs`}
        />
        <p className="mt-1 text-[11px] text-fg-faint">
          Keep <code>auto</code> to reuse the parent chat&apos;s model, or specify e.g.{" "}
          <code>google/gemini-2.5-flash</code> for lighter workers.
        </p>
      </label>

      <div className="flex items-center justify-between gap-3 rounded-xl border border-line bg-raised/40 px-4 py-3">
        <div>
          <p className="text-sm text-fg">Keep subagent chats in sidebar</p>
          <p className="text-xs text-fg-muted">
            Lists child chats nested under their parent chat so you can inspect or continue them
            later.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setDraft({ ...draft, keepChats: !draft.keepChats })}
          className={`relative h-5 w-9 shrink-0 rounded-full transition ${
            draft.keepChats ? "bg-accent" : "bg-raised"
          }`}
        >
          <span
            className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
              draft.keepChats ? "left-[1.125rem]" : "left-0.5"
            }`}
          />
        </button>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => void save()}
          disabled={saving || !dirty}
          className="inline-flex items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-2 text-sm text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent/20 disabled:opacity-40"
        >
          {saving ? (
            <LuRefreshCw className="h-4 w-4 animate-spin" />
          ) : saved ? (
            <LuCheck className="h-4 w-4" />
          ) : null}
          {saved ? "Saved" : "Save"}
        </button>
        <span className="text-xs text-fg-faint">
          Concurrency changes take effect immediately; tool enablement applies to newly started
          chats (or after <code>/reload</code>).
        </span>
      </div>
    </div>
  );
}
