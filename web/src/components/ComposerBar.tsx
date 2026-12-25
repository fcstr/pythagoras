import { LuGlobe, LuSparkles, LuWrench } from "react-icons/lu";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  api,
  type ChatMode,
  type PiConfig,
  type PiModel,
  type Session,
  type SessionToolsView,
} from "../api";
import { ContextPill } from "./ContextPill";
import { filterCatalogueModels, MAX_FILTERED_MODELS } from "../models-config";

/**
 * pi's levels, and the same list the server falls back to.
 *
 * Seeded so the effort slider is usable on the first click: it is gated on
 * having levels, and waiting for the catalogue meant the popover opened empty.
 * Replaced by whatever pi actually reports once that arrives.
 */
const DEFAULT_LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];

/**
 * The model catalogue, kept between sessions and reloads.
 *
 * Fetching it starts pi and enumerates a few hundred models, which is slow
 * enough that opening the picker sat on "Loading models…" every time. The
 * providers are portal-wide, so one cache serves every session, and it is only
 * refetched when somebody asks — a model list does not change on its own.
 */
const CATALOGUE_KEY = "modelCatalogue.v2";
const LEVELS_KEY = "pythagoras.thinkingLevels";
let syncedCatalogueOnce = false;

export function invalidateModelCatalogueCache(): void {
  syncedCatalogueOnce = false;
  try {
    localStorage.removeItem(CATALOGUE_KEY);
  } catch {
    // ignore storage errors
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("pythagoras-models-changed"));
  }
}

function readLevelsCache(): Record<string, string[]> {
  try {
    const raw = JSON.parse(localStorage.getItem(LEVELS_KEY) || "{}");
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
}

function cachedLevelsFor(provider?: string | null, model?: string | null): string[] {
  const key = `${provider ?? ""}:${model ?? ""}`;
  const known = readLevelsCache()[key];
  return Array.isArray(known) && known.length ? known : DEFAULT_LEVELS;
}

function saveLevelsFor(provider: string | undefined, model: string | undefined, levels: string[]) {
  if (!model || !levels.length) return;
  try {
    const map = readLevelsCache();
    map[`${provider ?? ""}:${model}`] = levels;
    localStorage.setItem(LEVELS_KEY, JSON.stringify(map));
  } catch {
    // ignore storage errors
  }
}

function cachedModels(): PiModel[] {
  try {
    const raw = localStorage.getItem(CATALOGUE_KEY);
    return raw ? (JSON.parse(raw) as PiModel[]) : [];
  } catch {
    return [];
  }
}

const cacheModels = (models: PiModel[]) => {
  try {
    if (models.length) localStorage.setItem(CATALOGUE_KEY, JSON.stringify(models));
    else localStorage.removeItem(CATALOGUE_KEY);
  } catch {
    // A full quota is not worth failing a dropdown over.
  }
};

const RECENTS_KEY = "pythagoras.recentModels";
const MAX_RECENTS = 4;

const modelKey = (m: { provider?: string; id: string }) => (m.provider ? `${m.provider}/${m.id}` : m.id);

const isSameModel = (
  a: { provider?: string; id?: string } | null | undefined,
  b: { provider?: string; id?: string } | null | undefined,
) => Boolean(a?.id && b?.id && a.id === b.id && (!a.provider || !b.provider || a.provider === b.provider));

function readRecents(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENTS_KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function pushRecent(key: string): string[] {
  const next = [key, ...readRecents().filter((x) => x !== key)].slice(0, MAX_RECENTS);
  try {
    localStorage.setItem(RECENTS_KEY, JSON.stringify(next));
  } catch {
    // Private mode or full storage — recents are a convenience, not a feature.
  }
  return next;
}

/** "Anthropic: Claude Sonnet 5" reads better as "Claude Sonnet 5". */
const shortName = (m?: { name?: string | null; id?: string | null } | null) =>
  (m?.name || m?.id || "pi's default").split(":").pop()!.trim();

/**
 * Where a model actually runs.
 *
 * A local provider is spelled `llama-server=http://host:port`, so the interesting
 * part is the scheme rather than the name — anything pointing at a URL is
 * something you are hosting, and everything else is somebody else's API.
 */
function origin(provider: string): { label: string; local: boolean } {
  if (/^(llama|llamacpp|llama-server|local|ollama|lmstudio|vllm)/i.test(provider) || provider.includes("://")) {
    return { label: provider.split("=")[0] || "local", local: true };
  }
  return { label: provider, local: false };
}

/** A word saying whose machine answers, because the model name never says. */
function OriginTag({ provider }: { provider: string }) {
  const o = origin(provider);
  return (
    <span
      title={provider}
      className={`ml-auto shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
        o.local ? "bg-ok/10 text-ok" : "bg-fg/5 text-fg-subtle"
      }`}
    >
      {o.local ? "local" : o.label}
    </span>
  );
}

/**
 * Toolbar under the composer: the session's live model and effort level as
 * pills you can click to change, plus context usage.
 */
export function ComposerBar({
  sessionId,
  session,
  running,
  panelRequest,
  onPanelConsumed,
  actions,
}: {
  sessionId: string;
  /** What the sidebar already knows, so the pills can paint immediately. */
  session: Session;
  running: boolean;
  /** Set by /model so the slash command opens the same picker as the pill. */
  panelRequest?: "model" | "effort" | null;
  onPanelConsumed?: () => void;
  actions?: ReactNode;
}) {
  // Seeded from the session row rather than starting empty. Waiting on a
  // request to draw the model name meant the pills appeared blank for as long
  // as the round trip took — and that request used to boot pi.
  const seed = (s: Session): PiConfig => ({
    live: false,
    state: {
      model: { id: s.model ?? "", name: s.model ?? "default", provider: s.provider ?? "" },
      thinkingLevel: s.thinking_level ?? "medium",
    },
    thinking: { levels: cachedLevelsFor(s.provider, s.model) },
    models: { models: cachedModels() },
    stats: null,
  });

  const [cfg, setCfg] = useState<PiConfig>(() => seed(session));
  /** True while a catalogue fetch is in flight — not "has one ever run". */
  const [loadingCatalogue, setLoadingCatalogue] = useState(false);
  const [open, setOpen] = useState<null | "model" | "effort" | "mode" | "tools">(null);
  const [browser, setBrowser] = useState(false);
  const [modes, setModes] = useState<ChatMode[]>([]);
  const [toolsView, setToolsView] = useState<SessionToolsView | null>(null);
  const [modeId, setModeId] = useState<string>(session.mode || "standard");

  useEffect(() => {
    setModeId(session.mode || "standard");
    api
      .modes()
      .then((r) => setModes(r.modes))
      .catch(() => {});
    api
      .sessionTools(sessionId)
      .then((t) => {
        setToolsView(t);
        setModeId(t.mode);
      })
      .catch(() => setToolsView(null));
  }, [sessionId, session.mode]);

  const activeMode = modes.find((m) => m.id === modeId);
  const offCount = toolsView ? toolsView.tools.filter((t) => !t.enabled && !t.optIn).length : 0;
  const optInOnCount = toolsView ? toolsView.tools.filter((t) => t.enabled && t.optIn).length : 0;

  const selectMode = async (id: string) => {
    setBusy(true);
    setConfigError(null);
    try {
      const r = await api.setSessionMode(sessionId, id);
      setModeId(r.mode);
      setToolsView(r.tools);
      setOpen(null);
      await load();
    } catch (e) {
      setConfigError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggleTool = async (toolName: string, nextEnabled: boolean) => {
    setBusy(true);
    setConfigError(null);
    try {
      const next = await api.toggleSessionTool(sessionId, toolName, nextEnabled);
      setToolsView(next);
    } catch (e) {
      setConfigError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const [hasBrowser, setHasBrowser] = useState(false);

  // The browser is optional and its answer changes only when somebody starts a
  // container, so this is asked once per session rather than polled.
  useEffect(() => {
    api
      .browser()
      .then((b) => {
        setHasBrowser(b.running || b.sessions.length > 0);
        setBrowser(b.sessions.some((x) => x.id === sessionId));
      })
      .catch(() => setHasBrowser(false));
  }, [sessionId]);
  const [showAll, setShowAll] = useState(false);
  const [filter, setFilter] = useState("");
  const [recents, setRecents] = useState<string[]>(readRecents);
  const [busy, setBusy] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);
  /** Where the handle sits mid-drag, before the change is sent. */
  const [dragEffort, setDragEffort] = useState<number | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const activeSessionIdRef = useRef(sessionId);
  activeSessionIdRef.current = sessionId;
  const loadSeqRef = useRef(0);
  const catalogueSeqRef = useRef(0);

  const load = () => {
    const targetSessionId = sessionId;
    const reqSeq = ++loadSeqRef.current;
    return api
      .config(targetSessionId)
      .then((next) => {
        if (activeSessionIdRef.current !== targetSessionId || loadSeqRef.current !== reqSeq) return;
        setCfg((prev) => ({
          ...next,
          // /config is the cheap route and reports neither, so anything already
          // known — seeded levels, a catalogue already fetched — is kept.
          thinking: next.thinking.levels.length ? next.thinking : prev.thinking,
          models: next.models.models.length ? next.models : prev.models,
        }));
      })
      .catch(() => {});
  };

  useEffect(() => {
    loadSeqRef.current += 1;
    catalogueSeqRef.current += 1;
    setCfg(seed(session));
    setOpen(null);
    setDragEffort(null);
    setLoadingCatalogue(false);
    setConfigError(null);
    load();
  }, [sessionId]);

  const refreshCatalogue = () => {
    const targetSessionId = sessionId;
    const reqSeq = ++catalogueSeqRef.current;
    setLoadingCatalogue(true);
    setConfigError(null);
    api
      .models(targetSessionId)
      .then((next) => {
        if (activeSessionIdRef.current !== targetSessionId || catalogueSeqRef.current !== reqSeq) {
          return;
        }
        setCfg(next);
        if (next.error) {
          setConfigError(next.error);
        } else {
          syncedCatalogueOnce = true;
          cacheModels(next.models?.models ?? []);
        }
        if (next.thinking?.levels?.length && next.state?.model?.id) {
          saveLevelsFor(next.state.model.provider, next.state.model.id, next.thinking.levels);
        }
      })
      .catch((e) => {
        if (activeSessionIdRef.current !== targetSessionId || catalogueSeqRef.current !== reqSeq) {
          return;
        }
        setConfigError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (activeSessionIdRef.current === targetSessionId && catalogueSeqRef.current === reqSeq) {
          setLoadingCatalogue(false);
        }
      });
  };

  // Paint immediately from localStorage cache, but refresh once per page load
  // (or after Settings -> Models edits) so newly configured providers appear.
  useEffect(() => {
    if (open === "model" && (!cfg.models.models.length || !syncedCatalogueOnce) && !loadingCatalogue) {
      refreshCatalogue();
    }
  }, [open]);

  useEffect(() => {
    const onChanged = () => {
      setCfg((prev) => ({ ...prev, models: { models: [] } }));
    };
    window.addEventListener("pythagoras-models-changed", onChanged);
    return () => window.removeEventListener("pythagoras-models-changed", onChanged);
  }, []);

  // Refresh once a run ends so token and cost figures stay current.
  useEffect(() => {
    if (!running) load();
  }, [running]);

  useEffect(() => {
    if (!panelRequest) return;
    setOpen(panelRequest);
    onPanelConsumed?.();
  }, [panelRequest]);

  useEffect(() => {
    if (!open) return;
    const close = () => {
      setOpen(null);
      setShowAll(false);
      setFilter("");
    };
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const currentModel: PiModel = cfg.state?.model ?? {
    id: "",
    name: "pi's default",
    provider: "",
  };
  const models = cfg.models.models ?? [];
  const byKey = useMemo(() => new Map(models.map((m) => [modelKey(m), m])), [models]);
  const byId = useMemo(() => {
    const map = new Map<string, PiModel>();
    for (const m of models) {
      if (!map.has(m.id)) map.set(m.id, m);
    }
    return map;
  }, [models]);

  // Short list: models picked here before, plus the current one.
  const quick = useMemo(() => {
    const out: PiModel[] = [];
    const seen = new Set<string>();
    const add = (m: PiModel | null | undefined) => {
      if (!m || !m.id) return;
      const k = modelKey(m);
      if (seen.has(k)) return;
      seen.add(k);
      out.push(m);
    };
    for (const entry of recents) {
      add(byKey.get(entry) ?? byId.get(entry));
    }
    if (
      currentModel.id &&
      currentModel.id !== "default" &&
      !(currentModel.id === "unknown" && currentModel.provider === "unknown")
    ) {
      add(byKey.get(modelKey(currentModel)) ?? currentModel);
    }
    return out;
  }, [recents, currentModel, byKey, byId]);

  const { visible: filtered, totalMatches } = useMemo(
    () => filterCatalogueModels(models, filter, MAX_FILTERED_MODELS),
    [models, filter]
  );

  const applyModel = async (target: Pick<PiModel, "provider" | "id">) => {
    setBusy(true);
    setConfigError(null);
    try {
      await api.setConfig(sessionId, { provider: target.provider, modelId: target.id });
      setRecents(pushRecent(modelKey(target)));
      await load();
      setOpen(null);
      setShowAll(false);
      setFilter("");
    } catch (e) {
      setConfigError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const levels = cfg.thinking.levels?.length ? cfg.thinking.levels : DEFAULT_LEVELS;
  const lastNonOffRef = useRef<string>("medium");
  useEffect(() => {
    if (cfg.state.thinkingLevel && cfg.state.thinkingLevel !== "off") {
      lastNonOffRef.current = cfg.state.thinkingLevel;
    }
    if (cfg.live && cfg.thinking?.levels?.length && currentModel.id) {
      saveLevelsFor(currentModel.provider, currentModel.id, cfg.thinking.levels);
    }
  }, [cfg.state?.thinkingLevel, currentModel.provider, currentModel.id, cfg.live, cfg.thinking?.levels]);

  const offLevel = levels.includes("off") ? "off" : null;
  const nonOffLevels = levels.filter((l) => l !== "off");
  const isBinaryThinking = Boolean(offLevel && nonOffLevels.length === 1);
  const thinkingOn = cfg.state.thinkingLevel !== "off";

  const setThinkingLevel = async (level: string) => {
    if (!level || level === cfg.state.thinkingLevel) {
      setDragEffort(null);
      return;
    }
    setBusy(true);
    setConfigError(null);
    try {
      await api.setConfig(sessionId, { thinkingLevel: level });
      await load();
    } catch (e) {
      setConfigError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      setDragEffort(null);
    }
  };

  const toggleThinkingBinary = () => {
    if (!offLevel || nonOffLevels.length === 0) return;
    if (thinkingOn) {
      void setThinkingLevel(offLevel);
    } else {
      const target = nonOffLevels.includes(lastNonOffRef.current)
        ? lastNonOffRef.current
        : nonOffLevels[Math.min(1, nonOffLevels.length - 1)] ?? nonOffLevels[0];
      void setThinkingLevel(target);
    }
  };

  const serverEffort = Math.max(0, levels.indexOf(cfg.state.thinkingLevel));
  // While dragging, the slider follows the pointer rather than the server. It
  // used to be disabled during the request, which dropped pointer capture and
  // ended the drag after a single step.
  const effortIndex = dragEffort ?? serverEffort;

  const commitEffort = async (index: number) => {
    const level = levels[index];
    if (!level || level === cfg.state.thinkingLevel) {
      setDragEffort(null);
      return;
    }
    setBusy(true);
    setConfigError(null);
    try {
      await api.setConfig(sessionId, { thinkingLevel: level });
      await load();
    } catch (e) {
      setConfigError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      setDragEffort(null);
    }
  };

  return (
    <div ref={ref} className="composer-toolbar relative text-xs">
      {configError && (
        <div className="absolute bottom-full left-0 mb-2 max-w-xs rounded-lg border border-danger/30 bg-surface px-2.5 py-1.5 text-[11px] text-danger shadow-lg">
          {configError}
        </div>
      )}
      <div className="composer-settings">
        <button
          type="button"
          disabled={busy}
          onClick={() => setOpen(open === "model" ? null : "model")}
          className={`max-w-[220px] truncate rounded-lg px-2 py-1.5 transition disabled:opacity-50 ${
            open === "model" ? "bg-fg/10 text-fg" : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
          }`}
          title={currentModel.id || currentModel.name}
        >
          <span className="inline-flex items-center gap-1.5">
            {origin(currentModel.provider).local && (
              <span className="h-1.5 w-1.5 rounded-full bg-ok" title="Running locally" />
            )}
            {shortName(currentModel)}
          </span>
        </button>
        {isBinaryThinking ? (
          <button
            type="button"
            role="switch"
            aria-checked={thinkingOn}
            disabled={busy}
            onClick={toggleThinkingBinary}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 transition disabled:opacity-50 ${
              thinkingOn
                ? "bg-warn/12 text-warn hover:bg-warn/20"
                : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
            }`}
            title={thinkingOn ? "Thinking is on (click to turn off)" : "Thinking is off (click to turn on)"}
          >
            <span>Thinking</span>
            <span
              className={`relative h-3.5 w-6 rounded-full transition ${
                thinkingOn ? "bg-warn" : "bg-raised ring-1 ring-inset ring-line"
              }`}
            >
              <span
                className={`absolute top-0.5 h-2.5 w-2.5 rounded-full bg-white transition-all ${
                  thinkingOn ? "left-3" : "left-0.5"
                }`}
              />
            </span>
          </button>
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={() => setOpen(open === "effort" ? null : "effort")}
            className={`rounded-lg px-2 py-1 capitalize transition disabled:opacity-50 ${
              open === "effort" ? "bg-fg/10 text-fg" : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
            }`}
            title="Effort / thinking level"
          >
            {cfg.state.thinkingLevel}
          </button>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={() => setOpen(open === "mode" ? null : "mode")}
          className={`inline-flex max-w-[140px] items-center gap-1 truncate rounded-lg px-2 py-1 transition disabled:opacity-50 ${
            open === "mode"
              ? "bg-fg/10 text-fg"
              : modeId !== "standard"
                ? "bg-accent/12 text-accent hover:bg-accent/20"
                : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
          }`}
          title="Chat mode"
        >
          <LuSparkles className="h-3 w-3 shrink-0" />
          <span className="truncate">{activeMode?.name ?? modeId}</span>
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => setOpen(open === "tools" ? null : "tools")}
          className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 transition disabled:opacity-50 ${
            open === "tools"
              ? "bg-fg/10 text-fg"
              : offCount > 0
                ? "bg-warn/12 text-warn hover:bg-warn/20"
                : optInOnCount > 0
                  ? "bg-accent/12 text-accent hover:bg-accent/20"
                  : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
          }`}
          title="Per-chat tool switches"
        >
          <LuWrench className="h-3 w-3 shrink-0" />
          {offCount > 0 && <span className="text-[10px] tabular-nums">{offCount} off</span>}
          {offCount === 0 && optInOnCount > 0 && (
            <span className="text-[10px] tabular-nums">+{optInOnCount}</span>
          )}
        </button>
        {/* Only where there is a browser to grant. On a deployment without the
            optional service this is not a disabled control, it is nothing. */}
        {hasBrowser && (
          <button
            onClick={async () => {
              const next = !browser;
              setBrowser(next);
              try {
                await api.setSessionBrowser(sessionId, next);
              } catch {
                setBrowser(!next);
              }
            }}
            className={`rounded-lg px-2 py-1 transition ${
              browser ? "bg-accent/12 text-accent" : "text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
            }`}
            title={
              browser
                ? "Browser on for this session — takes effect on its next start"
                : "Let this session drive the agent's browser"
            }
          >
            <LuGlobe className="h-3.5 w-3.5" />
          </button>
        )}
        {cfg.stats?.contextUsage && (
          <ContextPill
            sessionId={sessionId}
            cfg={cfg as PiConfig & { stats: NonNullable<PiConfig["stats"]> }}
            semanticCompactActive={Boolean(toolsView?.semanticCompactActive)}
            onChanged={load}
          />
        )}
        <span
          className={`ml-1 h-2 w-2 rounded-full ${running ? "animate-pulse bg-warn" : "bg-raised"}`}
          title={running ? "working" : "idle"}
        />
      </div>
      {actions && <div className="composer-actions">{actions}</div>}

      {/* Models */}
      {open === "model" && (
        <div className="absolute bottom-full right-0 mb-2 w-72 overflow-hidden rounded-xl border border-line bg-surface py-1 shadow-pop">
          <div className="flex items-center gap-2 px-3 py-1">
            <p className="text-[11px] text-fg-subtle">Models</p>
            <button
              type="button"
              onClick={refreshCatalogue}
              disabled={loadingCatalogue}
              title="Re-read the list from pi — needed after starting a local server"
              className="ml-auto rounded px-1 text-[11px] text-fg-faint transition hover:text-fg disabled:opacity-50"
            >
              {loadingCatalogue ? "refreshing…" : "refresh"}
            </button>
          </div>
          {!showAll ? (
            <>
              {quick.map((m) => (
                <button
                  key={modelKey(m)}
                  type="button"
                  onClick={() => applyModel(m)}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm text-fg hover:bg-raised"
                  title={modelKey(m)}
                >
                  <span className="truncate">{shortName(m)}</span>
                  {isSameModel(m, currentModel) && <span className="text-fg-muted">✓</span>}
                  <OriginTag provider={m.provider} />
                </button>
              ))}
              <div className="my-1 border-t border-line" />
              <button
                type="button"
                disabled={!models.length}
                onClick={() => setShowAll(true)}
                className="flex w-full items-center px-3 py-1.5 text-left text-sm text-fg-muted transition hover:bg-fg/5 disabled:opacity-50"
              >
                {models.length ? "More models" : loadingCatalogue ? "Loading models…" : "No models — refresh"}
                {models.length > 0 && <span className="ml-auto text-fg-subtle">›</span>}
              </button>
            </>
          ) : (
            <>
              <input
                autoFocus
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter models…"
                className="mx-2 mb-1 w-[calc(100%-1rem)] rounded border border-line bg-canvas px-2 py-1 text-xs outline-none focus:border-accent"
              />
              <div className="max-h-72 overflow-y-auto">
                {filtered.map((m) => (
                  <button
                    key={modelKey(m)}
                    type="button"
                    onClick={() => applyModel(m)}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm text-fg-muted hover:bg-raised"
                    title={modelKey(m)}
                  >
                    <span className="truncate">{shortName(m)}</span>
                    {isSameModel(m, cfg.state.model) && <span className="text-fg-muted">✓</span>}
                    <OriginTag provider={m.provider} />
                  </button>
                ))}
                {filtered.length === 0 && (
                  <p className="px-3 py-2 text-xs text-fg-subtle">
                    {models.length === 0
                      ? "No models available — configure a provider in Settings"
                      : "No matches"}
                  </p>
                )}
                {totalMatches > filtered.length && (
                  <p className="border-t border-line px-3 py-1.5 text-[11px] text-fg-faint">
                    Showing {filtered.length} of {totalMatches} — type to filter
                  </p>
                )}
              </div>
            </>
          )}
        </div>
      )}

      {/* Mode picker */}
      {open === "mode" && (
        <div className="absolute bottom-full left-0 mb-2 w-72 overflow-hidden rounded-xl border border-line bg-surface py-1 shadow-pop">
          <p className="px-3 py-1 text-[11px] text-fg-subtle">Chat mode</p>
          {modes.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => void selectMode(m.id)}
              className="flex w-full items-start gap-2 px-3 py-2 text-left transition hover:bg-raised"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-sm text-fg">{m.name}</span>
                  {m.toolsOff.length > 0 && (
                    <span className="rounded bg-warn/10 px-1 py-0.5 text-[9px] text-warn">
                      {m.toolsOff.length} off
                    </span>
                  )}
                </div>
                {m.description && (
                  <p className="line-clamp-2 text-[11px] text-fg-faint">{m.description}</p>
                )}
              </div>
              {m.id === modeId && <span className="mt-0.5 text-accent">✓</span>}
            </button>
          ))}
        </div>
      )}

      {/* Per-chat tool switches */}
      {open === "tools" && toolsView && (
        <div className="absolute bottom-full left-0 mb-2 max-h-80 w-72 overflow-y-auto rounded-xl border border-line bg-surface p-2 shadow-pop">
          <div className="mb-1 flex items-center justify-between px-1">
            <p className="text-[11px] font-medium text-fg-subtle">Tools in this chat</p>
            <span className="text-[10px] text-fg-faint">mode: {toolsView.modeName}</span>
          </div>
          <div className="space-y-1">
            {toolsView.tools.map((t) => (
              <button
                key={t.name}
                type="button"
                disabled={busy}
                onClick={() => void toggleTool(t.name, !t.enabled)}
                className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition hover:bg-fg/5 disabled:opacity-50"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-xs text-fg">{t.name}</span>
                    <span className="text-[10px] text-fg-faint">{t.group}</span>
                    {t.optIn && (
                      <span className="rounded bg-accent/10 px-1 py-0.5 text-[9px] text-accent">
                        opt-in
                      </span>
                    )}
                  </div>
                  <p className="truncate text-[10px] text-fg-subtle">{t.description}</p>
                </div>
                <span
                  className={`relative h-4 w-7 shrink-0 rounded-full transition ${
                    t.enabled ? "bg-accent" : "bg-raised"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ${
                      t.enabled ? "left-3.5" : "left-0.5"
                    }`}
                  />
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Effort */}
      {open === "effort" && levels.length > 0 && (
        <div className="absolute bottom-full right-0 mb-2 w-72 rounded-xl border border-line bg-surface p-3 shadow-pop">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm text-fg-muted">
              Effort <span className="capitalize text-fg">{levels[effortIndex] ?? cfg.state.thinkingLevel}</span>
            </p>
            {offLevel && nonOffLevels.length > 0 && (
              <button
                type="button"
                role="switch"
                aria-checked={thinkingOn}
                disabled={busy}
                onClick={toggleThinkingBinary}
                className="inline-flex items-center gap-1.5 text-[11px] text-fg-muted hover:text-fg disabled:opacity-50"
                title="Toggle thinking on or off"
              >
                <span>{thinkingOn ? "On" : "Off"}</span>
                <span
                  className={`relative h-4 w-7 rounded-full transition ${
                    thinkingOn ? "bg-warn" : "bg-raised ring-1 ring-inset ring-line"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ${
                      thinkingOn ? "left-3.5" : "left-0.5"
                    }`}
                  />
                </span>
              </button>
            )}
          </div>
          <div className="mt-3 flex justify-between text-[11px] text-fg-subtle">
            <span>Faster</span>
            <span>Smarter</span>
          </div>
          <input
            type="range"
            min={0}
            max={levels.length - 1}
            step={1}
            value={effortIndex}
            onChange={(e) => setDragEffort(Number(e.target.value))}
            onPointerUp={(e) => commitEffort(Number(e.currentTarget.value))}
            onKeyUp={(e) => commitEffort(Number(e.currentTarget.value))}
            onBlur={(e) => commitEffort(Number(e.currentTarget.value))}
            className="mt-1 w-full accent-[rgb(var(--warn))]"
          />
          <div className="mt-1 flex justify-between">
            {levels.map((lvl) => (
              <span
                key={lvl}
                title={lvl}
                className={`h-1 w-1 rounded-full ${
                  lvl === levels[effortIndex] ? "bg-warn" : "bg-raised"
                }`}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
