import { useEffect, useRef, useState } from "react";
import { LuChevronRight, LuRefreshCw } from "react-icons/lu";
import { api, type PiConfig } from "../api";
import { KeepRecent, useKeepRecentSave } from "./KeepRecent";

/**
 * Context fill is the number that decides whether a long session keeps working,
 * so it gets a permanent readout rather than a tooltip: a donut that fills and
 * changes colour, opening onto everything context-related in one place.
 */

const RING = { r: 7, stroke: 3 };
const CIRC = 2 * Math.PI * RING.r;

/** Green while there's room, amber once compaction is near, red when it's close. */
function tone(pct: number) {
  if (pct >= 90) return { stroke: "#f87171", text: "text-danger", bar: "bg-danger" };
  if (pct >= 75) return { stroke: "#fb923c", text: "text-warn", bar: "bg-warn" };
  if (pct >= 50) return { stroke: "#fbbf24", text: "text-warn", bar: "bg-warn" };
  return { stroke: "#34d399", text: "text-ok", bar: "bg-ok" };
}

function Donut({ pct, color }: { pct: number; color: string }) {
  const filled = Math.max(0, Math.min(100, pct));
  return (
    <svg width={18} height={18} viewBox="0 0 18 18" className="-rotate-90">
      <circle cx={9} cy={9} r={RING.r} fill="none" stroke="#3f3f46" strokeWidth={RING.stroke} />
      <circle
        cx={9}
        cy={9}
        r={RING.r}
        fill="none"
        stroke={color}
        strokeWidth={RING.stroke}
        strokeLinecap="round"
        strokeDasharray={`${(filled / 100) * CIRC} ${CIRC}`}
        className="transition-[stroke-dasharray] duration-500"
      />
    </svg>
  );
}

export function ContextPill({
  sessionId,
  cfg,
  semanticCompactActive = false,
  onChanged,
}: {
  sessionId: string;
  /** Only rendered once pi is live, so the stats are known to be there. */
  cfg: PiConfig & { stats: NonNullable<PiConfig["stats"]> };
  /** True when Semantic Compaction hook will intercept compaction for this session. */
  semanticCompactActive?: boolean;
  /** Stats move after compaction and after toggling auto-compaction. */
  onChanged: () => Promise<void> | void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<null | "compact" | "auto">(null);
  /** Read when the popup opens rather than with the transcript — it is pi's file. */
  const [keepRecent, setKeepRecent] = useState<number | null>(null);
  const [ctxInput, setCtxInput] = useState("");
  const [savingCtx, setSavingCtx] = useState(false);
  /** pi refuses to compact a short session, so its reason has to be visible. */
  const [note, setNote] = useState<{ text: string; error: boolean } | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  const usage = cfg.stats?.contextUsage ?? null;
  const usageWindow = usage?.contextWindow ?? 0;

  useEffect(() => {
    if (!open) return;
    setCtxInput(usageWindow ? String(usageWindow) : "");
    if (keepRecent !== null) return;
    api
      .settings()
      .then((r) => setKeepRecent(r.compaction.keepRecentTokens))
      .catch(() => {});
  }, [open, keepRecent, usageWindow]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!usage) return null;
  const pct = usage.percent ?? 0;
  const t = tone(pct);
  const auto = cfg.state?.autoCompactionEnabled !== false;
  const model = cfg.state?.model ?? null;

  const compactNow = async () => {
    setBusy("compact");
    setNote(null);
    try {
      await api.compact(sessionId);
      await onChanged();
      setNote({ text: "Compacted.", error: false });
    } catch (e) {
      setNote({ text: (e as Error).message, error: true });
    } finally {
      setBusy(null);
    }
  };

  /**
   * Saved when the drag ends, not on every step, and applied to open sessions
   * by the server — including this one, so the next compaction uses it.
   */
  const saveKeepRecent = useKeepRecentSave(
    (compaction) => setKeepRecent(compaction.keepRecentTokens),
    (error) => setNote({ text: error.message, error: true }),
  );

  const toggleAuto = async () => {
    setBusy("auto");
    setNote(null);
    try {
      await api.setConfig(sessionId, { autoCompaction: !auto });
      await onChanged();
    } catch (e) {
      setNote({ text: (e as Error).message, error: true });
    } finally {
      setBusy(null);
    }
  };

  const rows: [string, string][] = [
    ["Input", (cfg.stats.tokens?.input ?? 0).toLocaleString()],
    ["Output", (cfg.stats.tokens?.output ?? 0).toLocaleString()],
    ["Messages", String(cfg.stats.totalMessages ?? 0)],
    ["Tool calls", String(cfg.stats.toolCalls ?? 0)],
    ["Cost", `$${(cfg.stats.cost ?? 0).toFixed(4)}`],
  ];

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        title={`Context ${pct.toFixed(1)}% full`}
        className={`flex items-center gap-1.5 rounded px-2 py-1 ${
          open ? "bg-raised" : "hover:bg-raised"
        }`}
      >
        <Donut pct={pct} color={t.stroke} />
        <span className={`tabular-nums ${t.text}`}>{pct.toFixed(0)}%</span>
      </button>

      {open && (
        <div className="absolute bottom-full right-0 mb-2 w-72 rounded-xl border border-line bg-surface p-3 shadow-pop">
          <div className="flex items-baseline justify-between">
            <p className="text-sm text-fg-muted">Context</p>
            <p className={`text-sm tabular-nums ${t.text}`}>{pct.toFixed(1)}% full</p>
          </div>

          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-raised">
            <div
              className={`h-full rounded-full transition-all duration-500 ${t.bar}`}
              style={{ width: `${Math.min(100, pct)}%` }}
            />
          </div>
          <p className="mt-1.5 text-[11px] tabular-nums text-fg-subtle">
            {(usage.tokens ?? 0).toLocaleString()} of {(usage.contextWindow ?? 0).toLocaleString()} tokens ·{" "}
            {Math.max(0, (usage.contextWindow ?? 0) - (usage.tokens ?? 0)).toLocaleString()} left
          </p>

          <div className="my-3 border-t border-line" />

          <button
            type="button"
            onClick={toggleAuto}
            disabled={busy !== null}
            className="flex w-full items-center gap-2 rounded-lg px-1 py-1.5 text-left hover:bg-raised disabled:opacity-50"
          >
            <div className="min-w-0 flex-1">
              <p className="text-sm text-fg">Auto-compact</p>
              <p className="text-[11px] text-fg-subtle">Summarise automatically before it fills</p>
            </div>
            <span
              className={`relative h-5 w-9 shrink-0 rounded-full transition ${
                auto ? "bg-accent" : "bg-raised"
              }`}
            >
              <span
                className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
                  auto ? "left-[1.125rem]" : "left-0.5"
                }`}
              />
            </span>
          </button>

          {keepRecent !== null && (
            <div className="mt-2 rounded-lg bg-raised/40 px-2 py-2">
              <KeepRecent
                value={keepRecent}
                contextWindow={usage.contextWindow ?? 0}
                onChange={setKeepRecent}
                onCommit={saveKeepRecent}
                disabled={busy !== null}
              />
              <p className="mt-1.5 text-[11px] text-fg-faint">
                Kept word for word; only what is older is summarised. This is where a compaction
                lands, before the summary is added.
              </p>
            </div>
          )}

          <button
            type="button"
            onClick={compactNow}
            disabled={busy !== null}
            className="mt-1 flex w-full items-center gap-2 rounded-lg px-1 py-1.5 text-left hover:bg-raised disabled:opacity-50"
          >
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-1.5 text-sm text-fg">
                <span>Compact now</span>
                {semanticCompactActive && (
                  <span className="rounded bg-accent/15 px-1.5 py-0.5 text-[10px] font-medium text-accent">
                    Semantic
                  </span>
                )}
              </p>
              <p className="text-[11px] text-fg-subtle">
                {semanticCompactActive
                  ? "Archive turns into vector space + build Semantic Working Set"
                  : "Summarise the conversation so far"}
              </p>
            </div>
            {busy === "compact" ? (
              <LuRefreshCw className="h-4 w-4 shrink-0 animate-spin text-fg-muted" />
            ) : (
              <LuChevronRight className="h-4 w-4 shrink-0 text-fg-faint" />
            )}
          </button>

          {note && (
            <p className={`mt-2 text-[11px] ${note.error ? "text-danger" : "text-ok"}`}>
              {note.text}
            </p>
          )}

          <div className="my-3 border-t border-line" />

          <dl className="space-y-1">
            {rows.map(([label, value]) => (
              <div key={label} className="flex justify-between text-[11px]">
                <dt className="text-fg-subtle">{label}</dt>
                <dd className="tabular-nums text-fg-muted">{value}</dd>
              </div>
            ))}
          </dl>

          {model?.id && model.id !== "unknown" && model.id !== "default" && (
            <div className="mt-3 border-t border-line pt-2.5">
              <p className="mb-1 text-[11px] text-fg-subtle">Override model context window</p>
              <div className="flex items-center gap-1.5">
                <input
                  type="number"
                  min={1024}
                  max={10000000}
                  step={1024}
                  value={ctxInput}
                  onChange={(e) => setCtxInput(e.target.value)}
                  placeholder="Tokens"
                  className="min-w-0 flex-1 rounded-lg border border-line bg-raised/60 px-2 py-1 font-mono text-[11px] text-fg outline-none focus:border-accent/60"
                />
                <button
                  type="button"
                  disabled={savingCtx || !ctxInput.trim()}
                  onClick={async () => {
                    setSavingCtx(true);
                    setNote(null);
                    try {
                      const spec = model.provider
                        ? `${model.provider}/${model.id}`
                        : model.id;
                      await api.setModelContextWindow(spec, Number(ctxInput));
                      await onChanged();
                      setNote({ text: "Context window updated.", error: false });
                    } catch (e) {
                      setNote({ text: (e as Error).message, error: true });
                    } finally {
                      setSavingCtx(false);
                    }
                  }}
                  className="rounded-lg bg-accent/12 px-2 py-1 text-[11px] text-accent hover:bg-accent/20 disabled:opacity-40"
                >
                  {savingCtx ? "…" : "Set"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
