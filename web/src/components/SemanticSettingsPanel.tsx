import { useCallback, useEffect, useState } from "react";
import {
  LuCheck,
  LuCompass,
  LuDatabase,
  LuGitBranch,
  LuRefreshCw,
  LuSearch,
} from "react-icons/lu";
import {
  api,
  type SemanticConfig,
  type SemanticHit,
  type SemanticMapResponse,
  type SemanticStats,
  type Workspace,
} from "../api";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const primaryCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";

export function SemanticSettingsPanel({ onError }: { onError: (msg: string) => void }) {
  const [cfg, setCfg] = useState<SemanticConfig | null>(null);
  const [embedUrl, setEmbedUrl] = useState("");
  const [embedKey, setEmbedKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [embedModel, setEmbedModel] = useState("");
  const [localDim, setLocalDim] = useState("256");
  const [compactAll, setCompactAll] = useState(false);
  const [autoIndex, setAutoIndex] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  // Live workspace vector explorer
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [wsPath, setWsPath] = useState("");
  const [stats, setStats] = useState<SemanticStats | null>(null);
  const [mapData, setMapData] = useState<SemanticMapResponse | null>(null);
  const [indexing, setIndexing] = useState(false);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SemanticHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [expanded, setExpanded] = useState<{ id: string; title: string; text: string } | null>(null);

  const hydrate = (c: SemanticConfig) => {
    setCfg(c);
    setEmbedUrl(c.embedBaseUrl);
    setEmbedKey("");
    setClearKey(false);
    setEmbedModel(c.embedModel);
    setLocalDim(String(c.localDim));
    setCompactAll(c.semanticCompactionAllModes);
    setAutoIndex(c.autoIndexOnQuery);
  };

  useEffect(() => {
    api
      .semanticConfig()
      .then(hydrate)
      .catch((e) => onError((e as Error).message));
    api
      .workspaces()
      .then((r) => {
        setWorkspaces(r.workspaces);
        if (r.workspaces.length && !wsPath) setWsPath(r.workspaces[0].path);
      })
      .catch(() => {});
  }, [onError]);

  const refreshStats = useCallback(
    async (target: string) => {
      if (!target) return;
      try {
        const s = await api.semanticStats(target);
        setStats(s);
      } catch (e) {
        onError((e as Error).message);
      }
    },
    [onError],
  );

  useEffect(() => {
    if (wsPath) void refreshStats(wsPath);
  }, [wsPath, refreshStats]);

  if (!cfg) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading semantic settings…
      </p>
    );
  }

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    try {
      const next = await api.saveSemanticConfig({
        embedBaseUrl: embedUrl,
        ...(embedKey ? { embedApiKey: embedKey } : clearKey ? { embedApiKey: null } : {}),
        embedModel,
        localDim: Number(localDim) || 256,
        semanticCompactionAllModes: compactAll,
        autoIndexOnQuery: autoIndex,
      });
      hydrate(next);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const runIndex = async (force: boolean) => {
    if (!wsPath) return;
    setIndexing(true);
    try {
      const st = await api.semanticIndex(wsPath, force);
      setStats(st);
      const m = await api.semanticMap(wsPath, 8);
      setMapData(m);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setIndexing(false);
    }
  };

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wsPath || !query.trim()) return;
    setSearching(true);
    try {
      const r = await api.semanticSearch(wsPath, query.trim(), 10);
      setHits(r.hits);
      setExpanded(null);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const runNear = async (nodeId: string) => {
    if (!wsPath) return;
    setSearching(true);
    try {
      const r = await api.semanticNavigate(wsPath, { mode: "near", nodeId, limit: 8 });
      setHits(r.hits || []);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const runExpand = async (nodeId: string) => {
    if (!wsPath) return;
    try {
      const r = await api.semanticExpand(wsPath, [nodeId], "full");
      const first = r.nodes[0];
      if (first) {
        setExpanded({
          id: first.id,
          title: `${first.name} (${first.filePath}:L${first.lines[0]}-${first.lines[1]})`,
          text: first.text,
        });
      }
    } catch (err) {
      onError((err as Error).message);
    }
  };

  return (
    <div className="space-y-6">
      <form onSubmit={save} className="space-y-4 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-fg">
              Semantic Context Framework <span className="ml-1 rounded bg-accent/15 px-1.5 py-0.5 text-[10px] text-accent">Experimental</span>
            </h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Powers the <strong>Semantic (Experimental)</strong> chat mode (vector-space &amp; AST
              graph navigation instead of raw file reads) and semantic conversation compaction.
              Active embedder: <code className="font-mono text-fg-muted">{cfg.activeProvider}</code>.
            </p>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block sm:col-span-2">
            <span className="text-xs text-fg-muted">
              OpenAI-compatible Embeddings Base URL (blank = zero-dep local hybrid vectors)
            </span>
            <input
              value={embedUrl}
              onChange={(e) => setEmbedUrl(e.target.value)}
              placeholder="http://10.0.0.157:8080  or  http://127.0.0.1:11434  or  https://api.openai.com"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Embedding model</span>
            <input
              value={embedModel}
              onChange={(e) => setEmbedModel(e.target.value)}
              placeholder="nomic-embed-text / bge-m3 / text-embedding-3-small"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">
              API key {cfg.hasEmbedApiKey ? "(stored — leave blank to keep)" : "(optional)"}
            </span>
            <input
              type="password"
              value={embedKey}
              onChange={(e) => {
                setEmbedKey(e.target.value);
                if (e.target.value) setClearKey(false);
              }}
              placeholder={cfg.hasEmbedApiKey ? "••••••••" : "Optional"}
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Local fallback vector dimensions</span>
            <input
              type="number"
              min={64}
              max={1024}
              step={64}
              value={localDim}
              onChange={(e) => setLocalDim(e.target.value)}
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
        </div>

        {cfg.hasEmbedApiKey && !embedKey && (
          <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-faint">
            <input
              type="checkbox"
              className="accent-accent"
              checked={clearKey}
              onChange={(e) => setClearKey(e.target.checked)}
            />
            Clear stored embeddings API key
          </label>
        )}

        <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-muted">
          <input
            type="checkbox"
            className="accent-accent"
            checked={compactAll}
            onChange={(e) => setCompactAll(e.target.checked)}
          />
          <span>
            Enable <strong>semantic compaction</strong> across all chat modes (always on in Semantic
            mode — archives compacted turns linked to exact code symbol IDs)
          </span>
        </label>

        <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-muted">
          <input
            type="checkbox"
            className="accent-accent"
            checked={autoIndex}
            onChange={(e) => setAutoIndex(e.target.checked)}
          />
          <span>Auto-sync changed files incrementally before semantic queries</span>
        </label>

        <button type="submit" disabled={saving} className={primaryCls}>
          {saving ? (
            <>
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Saving…
            </>
          ) : saved ? (
            <>
              <LuCheck className="h-3.5 w-3.5" /> Saved
            </>
          ) : (
            "Save semantic settings"
          )}
        </button>
      </form>

      {/* Live Workspace Vector Explorer */}
      <section className="space-y-3 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-sm font-medium text-fg">
              <LuCompass className="h-4 w-4 text-accent" /> Workspace Vector Explorer
            </h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Index a workspace, inspect its conceptual clusters, and test hybrid search or
              neighbor navigation live.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={wsPath}
            onChange={(e) => {
              setWsPath(e.target.value);
              setMapData(null);
              setHits([]);
              setExpanded(null);
            }}
            className={`${inputCls} w-auto min-w-[14rem] flex-1 text-xs`}
          >
            {workspaces.map((w) => (
              <option key={w.path} value={w.path} className="bg-surface text-fg">
                {w.name} ({w.path})
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={indexing || !wsPath}
            onClick={() => void runIndex(false)}
            className={primaryCls}
          >
            <LuDatabase className={`h-3.5 w-3.5 ${indexing ? "animate-pulse" : ""}`} />
            {indexing ? "Indexing…" : "Index & Map"}
          </button>
          <button
            type="button"
            disabled={indexing || !wsPath}
            onClick={() => void runIndex(true)}
            className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-fg-muted hover:text-fg disabled:opacity-40"
          >
            Force rebuild
          </button>
        </div>

        {stats && (
          <div className="flex flex-wrap gap-2 text-[11px] font-mono text-fg-muted">
            <span className="rounded bg-surface px-2 py-0.5 border border-line">
              {stats.files} files
            </span>
            <span className="rounded bg-surface px-2 py-0.5 border border-line">
              {stats.nodes} nodes
            </span>
            <span className="rounded bg-surface px-2 py-0.5 border border-line">
              {stats.edges} graph edges
            </span>
            <span className="rounded bg-surface px-2 py-0.5 border border-line">
              {stats.embedProvider}
            </span>
          </div>
        )}

        <form onSubmit={runSearch} className="flex gap-2">
          <div className="relative flex-1">
            <LuSearch className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Query vector space (e.g. 'authentication session cookies' or 'compaction')…"
              className={`${inputCls} pl-8 text-xs`}
            />
          </div>
          <button type="submit" disabled={searching || !wsPath || !query.trim()} className={primaryCls}>
            Search
          </button>
        </form>

        {hits.length > 0 && (
          <div className="space-y-1.5">
            {hits.map((h) => (
              <div
                key={h.id}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface/70 px-3 py-2 text-xs"
              >
                <span className="font-mono text-[10px] text-accent">{h.id}</span>
                <span className="rounded bg-fg/10 px-1.5 py-0.5 font-mono text-[10px] text-fg-muted">
                  {h.kind}
                </span>
                <span className="font-medium text-fg">{h.name}</span>
                <span className="font-mono text-[10px] text-fg-faint">
                  {h.filePath}:L{h.lines[0]}-{h.lines[1]}
                </span>
                <span className="ml-auto font-mono text-[10px] text-fg-subtle">
                  {h.score.toFixed(3)} · {h.inEdges}↙ {h.outEdges}↗
                </span>
                <button
                  type="button"
                  onClick={() => void runNear(h.id)}
                  className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
                >
                  Near
                </button>
                <button
                  type="button"
                  onClick={() => void runExpand(h.id)}
                  className="rounded border border-line px-1.5 py-0.5 text-[10px] text-accent hover:bg-accent/10"
                >
                  Expand
                </button>
              </div>
            ))}
          </div>
        )}

        {expanded && (
          <div className="rounded-lg border border-accent/30 bg-canvas p-3">
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="font-mono text-accent">{expanded.id} — {expanded.title}</span>
              <button
                type="button"
                onClick={() => setExpanded(null)}
                className="text-fg-faint hover:text-fg"
              >
                Close
              </button>
            </div>
            <pre className="max-h-60 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-fg-muted">
              {expanded.text}
            </pre>
          </div>
        )}

        {mapData && mapData.clusters.length > 0 && (
          <div className="space-y-2 pt-1">
            <p className="flex items-center gap-1.5 text-xs font-medium text-fg-muted">
              <LuGitBranch className="h-3.5 w-3.5 text-accent" /> Conceptual Clusters ({mapData.clusters.length})
            </p>
            <div className="grid gap-2 sm:grid-cols-2">
              {mapData.clusters.map((c) => (
                <div
                  key={c.cluster}
                  className="rounded-lg border border-line bg-surface/60 p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-fg">{c.label}</span>
                    <span className="font-mono text-[10px] text-fg-faint">
                      {c.nodeCount} nodes · {c.cohesion}
                    </span>
                  </div>
                  <div className="mt-1.5 space-y-0.5">
                    {c.representatives.slice(0, 3).map((r) => (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => void runExpand(r.id)}
                        className="flex w-full items-center gap-1.5 truncate rounded px-1 py-0.5 text-left font-mono text-[10px] text-fg-muted hover:bg-fg/10 hover:text-fg"
                      >
                        <span className="text-accent">{r.id}</span>
                        <span className="truncate">{r.name}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
