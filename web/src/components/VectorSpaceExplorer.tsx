import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  LuArrowRightLeft,
  LuCompass,
  LuDatabase,
  LuExternalLink,
  LuGitBranch,
  LuHistory,
  LuLayers,
  LuMinus,
  LuNetwork,
  LuPlus,
  LuRefreshCw,
  LuSearch,
  LuSparkles,
  LuX,
} from "react-icons/lu";
import {
  api,
  type SemanticCompactionRecord,
  type SemanticExpandedNode,
  type SemanticHit,
  type SemanticMapResponse,
  type SemanticPoint,
  type SemanticRecallResponse,
  type SemanticStats,
} from "../api";

const CLUSTER_COLORS = [
  "#60a5fa", // blue
  "#34d399", // emerald
  "#f472b6", // pink
  "#fbbf24", // amber
  "#a78bfa", // violet
  "#22d3ee", // cyan
  "#fb923c", // orange
  "#a3e635", // lime
  "#f87171", // rose
  "#38bdf8", // sky
  "#c084fc", // purple
  "#2dd4bf", // teal
];

function clusterColor(cluster: string): string {
  if (cluster === "memory") return "#f59e0b";
  const m = /^c-(\d+)$/.exec(cluster);
  const idx = m ? Math.max(0, Number(m[1]) - 1) : 0;
  return CLUSTER_COLORS[idx % CLUSTER_COLORS.length];
}

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 text-xs text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const primaryCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent/15 px-2.5 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";

type SubTab = "explore" | "clusters" | "memory";

interface NavResult {
  label: string;
  mode: "search" | "near" | "bridge" | "steer" | "graph";
  anchorId?: string;
  bridgePair?: [string, string];
  hits: SemanticHit[];
  incoming?: SemanticHit[];
  outgoing?: SemanticHit[];
}

export function VectorSpaceExplorer({
  workspace,
  sessionId,
  compact = false,
  activeNodeIds = [],
  requestedNode,
  onOpenFile,
  onError,
}: {
  workspace: string;
  sessionId?: string;
  compact?: boolean;
  activeNodeIds?: string[];
  requestedNode?: { id: string; seq: number } | null;
  onOpenFile?: (relPath: string) => void;
  onError: (msg: string) => void;
}) {
  const [subTab, setSubTab] = useState<SubTab>("explore");
  const [stats, setStats] = useState<SemanticStats | null>(null);
  const [mapData, setMapData] = useState<SemanticMapResponse | null>(null);
  const [loadingMap, setLoadingMap] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const [showEdges, setShowEdges] = useState(true);
  const [clusterFilter, setClusterFilter] = useState<string | null>(null);

  // Search & Navigation state
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [searching, setSearching] = useState(false);
  const [navResult, setNavResult] = useState<NavResult | null>(null);

  // Interactive Bridge & Steer builders
  const [bridgeAnchor, setBridgeAnchor] = useState<{ id: string; name: string } | null>(null);
  const [steerToward, setSteerToward] = useState<{ id: string; name: string }[]>([]);
  const [steerAway, setSteerAway] = useState<{ id: string; name: string }[]>([]);
  const [steerBeta, setSteerBeta] = useState(0.65);

  // Selected / Expanded node
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hovered, setHovered] = useState<SemanticPoint | null>(null);
  const [expandLevel, setExpandLevel] = useState<"signature" | "skeleton" | "full">("full");
  const [expanded, setExpanded] = useState<SemanticExpandedNode | null>(null);
  const [expanding, setExpanding] = useState(false);

  // Memory & Compactions
  const [compactions, setCompactions] = useState<SemanticCompactionRecord[]>([]);
  const [recallQuery, setRecallQuery] = useState("");
  const [recallData, setRecallData] = useState<SemanticRecallResponse | null>(null);
  const [loadingMemory, setLoadingMemory] = useState(false);

  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const activeSet = useMemo(() => new Set(activeNodeIds), [activeNodeIds]);

  const loadStatsAndMap = useCallback(
    async (ws: string, loadMapIfIndexed: boolean) => {
      if (!ws) return;
      try {
        const s = await api.semanticStats(ws, sessionId);
        setStats(s);
        if (loadMapIfIndexed && s.nodes > 0) {
          setLoadingMap(true);
          try {
            const m = await api.semanticMap(ws, compact ? 6 : 8, sessionId);
            setMapData(m);
            setStats(m.stats);
          } finally {
            setLoadingMap(false);
          }
        }
      } catch (e) {
        onErrorRef.current((e as Error).message);
      }
    },
    [sessionId, compact],
  );

  const loadMemory = useCallback(
    async (q = "") => {
      if (!workspace) return;
      setLoadingMemory(true);
      try {
        const [compRes, recRes] = await Promise.all([
          api.semanticCompactions(sessionId),
          sessionId ? api.semanticRecall(workspace, sessionId, q, 12) : Promise.resolve(null),
        ]);
        setCompactions(compRes.compactions);
        if (recRes) setRecallData(recRes);
      } catch (e) {
        onErrorRef.current((e as Error).message);
      } finally {
        setLoadingMemory(false);
      }
    },
    [workspace, sessionId],
  );

  useEffect(() => {
    setMapData(null);
    setNavResult(null);
    setExpanded(null);
    setSelectedId(null);
    setBridgeAnchor(null);
    setSteerToward([]);
    setSteerAway([]);
    setClusterFilter(null);
    if (workspace) void loadStatsAndMap(workspace, true);
  }, [workspace, loadStatsAndMap]);

  useEffect(() => {
    if (subTab === "memory") void loadMemory(recallQuery);
  }, [subTab, loadMemory, recallQuery]);

  const runExpand = useCallback(
    async (
      nodeId: string,
      level: "signature" | "skeleton" | "full" = expandLevel,
      startLine?: number,
    ) => {
      if (!workspace || !nodeId) return;
      setSelectedId(nodeId);
      setExpanding(true);
      try {
        const r = await api.semanticExpand(workspace, [nodeId], level, {
          sessionId,
          startLine,
          maxLines: compact ? 100 : 160,
        });
        const first = r.nodes[0];
        if (first) {
          setExpanded(first);
          setExpandLevel(level);
        }
      } catch (err) {
        onErrorRef.current((err as Error).message);
      } finally {
        setExpanding(false);
      }
    },
    [workspace, sessionId, compact, expandLevel],
  );

  useEffect(() => {
    if (requestedNode?.id) {
      setSubTab("explore");
      void runExpand(requestedNode.id, "full");
    }
  }, [requestedNode, runExpand]);

  const runIndex = async (force: boolean) => {
    if (!workspace) return;
    setIndexing(true);
    try {
      const st = await api.semanticIndex(workspace, force);
      setStats(st);
      const m = await api.semanticMap(workspace, compact ? 6 : 8, sessionId);
      setMapData(m);
      setStats(m.stats);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setIndexing(false);
    }
  };

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!workspace || !query.trim()) return;
    setSearching(true);
    try {
      const r = await api.semanticSearch(workspace, query.trim(), 12, {
        sessionId,
        kind: kindFilter || undefined,
      });
      setNavResult({
        label: `Search "${r.query}" (${r.hits.length} hits)`,
        mode: "search",
        hits: r.hits,
      });
      setSubTab("explore");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const runNear = async (nodeId: string, name?: string) => {
    if (!workspace) return;
    setSearching(true);
    setSelectedId(nodeId);
    try {
      const r = await api.semanticNavigate(workspace, {
        mode: "near",
        nodeId,
        sessionId,
        limit: 10,
      });
      setNavResult({
        label: `Near ${name || nodeId}`,
        mode: "near",
        anchorId: nodeId,
        hits: r.hits || [],
      });
      setSubTab("explore");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const runGraph = async (nodeId: string, name?: string) => {
    if (!workspace) return;
    setSearching(true);
    setSelectedId(nodeId);
    try {
      const r = await api.semanticNavigate(workspace, {
        mode: "graph",
        nodeId,
        sessionId,
        limit: 12,
      });
      setNavResult({
        label: `AST & Memory Graph around ${name || nodeId}`,
        mode: "graph",
        anchorId: nodeId,
        hits: [...(r.outgoing || []), ...(r.incoming || [])],
        outgoing: r.outgoing || [],
        incoming: r.incoming || [],
      });
      setSubTab("explore");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const handleBridgePick = async (nodeId: string, name: string) => {
    if (!bridgeAnchor || bridgeAnchor.id === nodeId) {
      setBridgeAnchor({ id: nodeId, name });
      return;
    }
    if (!workspace) return;
    const from = bridgeAnchor;
    setSearching(true);
    try {
      const r = await api.semanticNavigate(workspace, {
        mode: "bridge",
        nodeId: from.id,
        targetId: nodeId,
        sessionId,
        limit: 10,
      });
      setNavResult({
        label: `Bridge: ${from.name} ↔ ${name}`,
        mode: "bridge",
        bridgePair: [from.id, nodeId],
        hits: r.hits || [],
      });
      setBridgeAnchor(null);
      setSubTab("explore");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const addSteer = (side: "toward" | "away", id: string, name: string) => {
    if (side === "toward") {
      setSteerAway((prev) => prev.filter((x) => x.id !== id));
      setSteerToward((prev) => (prev.some((x) => x.id === id) ? prev : [...prev, { id, name }]));
    } else {
      setSteerToward((prev) => prev.filter((x) => x.id !== id));
      setSteerAway((prev) => (prev.some((x) => x.id === id) ? prev : [...prev, { id, name }]));
    }
  };

  const runSteer = async () => {
    if (!workspace || steerToward.length === 0) return;
    setSearching(true);
    try {
      const r = await api.semanticNavigate(workspace, {
        mode: "steer",
        toward: steerToward.map((x) => x.id),
        away: steerAway.map((x) => x.id),
        beta: steerBeta,
        sessionId,
        limit: 10,
      });
      setNavResult({
        label: `Steer +[${steerToward.map((x) => x.name).join(", ")}]` +
          (steerAway.length ? ` -[${steerAway.map((x) => x.name).join(", ")}]` : ""),
        mode: "steer",
        hits: r.hits || [],
      });
      setSubTab("explore");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSearching(false);
    }
  };

  const points = useMemo(() => mapData?.points || [], [mapData]);
  const pointById = useMemo(() => {
    const m = new Map<string, SemanticPoint>();
    for (const p of points) m.set(p.id, p);
    return m;
  }, [points]);
  const hitIdSet = useMemo(() => new Set((navResult?.hits || []).map((h) => h.id)), [navResult]);
  const towardIdSet = useMemo(() => new Set(steerToward.map((x) => x.id)), [steerToward]);
  const awayIdSet = useMemo(() => new Set(steerAway.map((x) => x.id)), [steerAway]);

  // SVG viewport projection helpers
  const W = 520;
  const H = compact ? 230 : 280;
  const PAD = 26;
  const toX = (x: number) => PAD + ((x + 1) / 2) * (W - PAD * 2);
  const toY = (y: number) => H - PAD - ((y + 1) / 2) * (H - PAD * 2);

  const visiblePoints = useMemo(
    () => (clusterFilter ? points.filter((p) => p.cluster === clusterFilter) : points),
    [points, clusterFilter],
  );

  const renderHitRow = (h: SemanticHit, badge?: string) => (
    <div
      key={`${badge || ""}-${h.id}-${h.relation || ""}`}
      className={`flex flex-wrap items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition ${
        selectedId === h.id
          ? "border-accent/50 bg-accent/10"
          : "border-line bg-surface/70 hover:border-fg-faint/40"
      }`}
    >
      <button
        type="button"
        onClick={() => void runExpand(h.id)}
        className="font-mono text-[10px] text-accent hover:underline"
        title="Expand source"
      >
        {h.id}
      </button>
      <span className="rounded bg-fg/10 px-1 py-0.5 font-mono text-[9px] text-fg-muted">
        {h.kind}
      </span>
      {h.relation && (
        <span className="rounded bg-accent/15 px-1 py-0.5 font-mono text-[9px] text-accent">
          {badge ? `${badge} ` : ""}{h.relation}
        </span>
      )}
      <span className="min-w-0 truncate font-medium text-fg" title={h.signature}>
        {h.name}
      </span>
      <span className="truncate font-mono text-[10px] text-fg-faint">
        {h.filePath}:L{h.lines[0]}-{h.lines[1]}
      </span>
      <span className="ml-auto font-mono text-[10px] tabular-nums text-fg-subtle">
        {typeof h.simFrom === "number"
          ? `${h.score.toFixed(2)} (${h.simFrom}/${h.simTo})`
          : `${h.score.toFixed(3)} · ${h.inEdges}↙ ${h.outEdges}↗`}
      </span>
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => void runNear(h.id, h.name)}
          title="Vector-space nearest neighbors"
          className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
        >
          Near
        </button>
        <button
          type="button"
          onClick={() => void handleBridgePick(h.id, h.name)}
          title={
            bridgeAnchor
              ? `Bridge from ${bridgeAnchor.name} to ${h.name}`
              : "Pick first anchor for vector Bridge"
          }
          className={`rounded border px-1.5 py-0.5 text-[10px] transition ${
            bridgeAnchor?.id === h.id
              ? "border-accent bg-accent/20 text-accent"
              : "border-line text-fg-muted hover:text-fg"
          }`}
        >
          {bridgeAnchor && bridgeAnchor.id !== h.id ? "Bridge →" : "Bridge"}
        </button>
        <button
          type="button"
          onClick={() => void runGraph(h.id, h.name)}
          title="AST & memory graph edges"
          className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
        >
          Graph
        </button>
        <button
          type="button"
          onClick={() => addSteer("toward", h.id, h.name)}
          title="Steer toward (+)"
          className="rounded border border-line px-1 py-0.5 text-[10px] text-ok hover:bg-ok/10"
        >
          +
        </button>
        <button
          type="button"
          onClick={() => addSteer("away", h.id, h.name)}
          title="Steer away (-)"
          className="rounded border border-line px-1 py-0.5 text-[10px] text-danger hover:bg-danger/10"
        >
          −
        </button>
      </div>
    </div>
  );

  return (
    <div className={compact ? "h-full min-h-0 overflow-y-auto p-3" : ""}>
      <div className="space-y-3">
      {/* Toolbar & Stats */}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={indexing || !workspace}
          onClick={() => void runIndex(false)}
          className={primaryCls}
        >
          <LuDatabase className={`h-3.5 w-3.5 ${indexing ? "animate-pulse" : ""}`} />
          {indexing ? "Indexing…" : stats && stats.nodes > 0 ? "Sync & Map" : "Index & Map"}
        </button>
        <button
          type="button"
          disabled={indexing || !workspace}
          onClick={() => void runIndex(true)}
          className="rounded-lg border border-line px-2 py-1.5 text-xs text-fg-muted transition hover:text-fg disabled:opacity-40"
        >
          Force rebuild
        </button>

        <div className="ml-auto flex items-center gap-1 rounded-lg border border-line bg-surface/60 p-0.5 text-[11px]">
          {(
            [
              ["explore", "2D Map & Query", LuCompass],
              ["clusters", "Clusters", LuLayers],
              ["memory", "Memory", LuHistory],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              type="button"
              onClick={() => setSubTab(id)}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-1 transition ${
                subTab === id
                  ? "bg-accent/15 font-medium text-accent"
                  : "text-fg-muted hover:text-fg"
              }`}
            >
              <Icon className="h-3 w-3" />
              <span>{label}</span>
            </button>
          ))}
        </div>
      </div>

      {stats && (
        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-fg-muted">
          <span className="rounded border border-line bg-surface px-1.5 py-0.5">
            {stats.files} files
          </span>
          <span className="rounded border border-line bg-surface px-1.5 py-0.5">
            {stats.nodes} nodes
          </span>
          <span className="rounded border border-line bg-surface px-1.5 py-0.5">
            {stats.edges} edges
          </span>
          {stats.memoryNodes > 0 && (
            <span className="rounded border border-warn/30 bg-warn/10 px-1.5 py-0.5 text-warn">
              {stats.memoryNodes} memory turns
            </span>
          )}
          <span className="rounded border border-line bg-surface px-1.5 py-0.5">
            {stats.embedProvider}
            {stats.embedDim ? ` · ${stats.embedDim}d` : ""}
          </span>
        </div>
      )}

      {/* Search Bar */}
      <form onSubmit={runSearch} className="flex items-center gap-1.5">
        <div className="relative min-w-0 flex-1">
          <LuSearch className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Query vector space…"
            className={`${inputCls} pl-8`}
          />
        </div>
        <select
          value={kindFilter}
          onChange={(e) => setKindFilter(e.target.value)}
          aria-label="Filter node kind"
          className="w-24 shrink-0 rounded-lg border border-line bg-raised/60 px-2 py-1.5 text-xs text-fg outline-none transition focus:border-accent/60"
        >
          <option value="" className="bg-surface text-fg">All kinds</option>
          <option value="function" className="bg-surface text-fg">function</option>
          <option value="class" className="bg-surface text-fg">class</option>
          <option value="method" className="bg-surface text-fg">method</option>
          <option value="interface" className="bg-surface text-fg">interface</option>
          <option value="section" className="bg-surface text-fg">section</option>
          <option value="module" className="bg-surface text-fg">module</option>
          <option value="memory_turn" className="bg-surface text-fg">memory_turn</option>
        </select>
        <button
          type="submit"
          disabled={searching || !workspace || !query.trim()}
          className={primaryCls}
        >
          {searching ? <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> : "Search"}
        </button>
      </form>

      {/* Active Bridge / Steer Builders */}
      {(bridgeAnchor || steerToward.length > 0 || steerAway.length > 0) && (
        <div className="space-y-1.5 rounded-lg border border-accent/25 bg-accent/5 p-2 text-[11px]">
          {bridgeAnchor && (
            <div className="flex flex-wrap items-center gap-1.5">
              <LuArrowRightLeft className="h-3.5 w-3.5 text-accent" />
              <span className="text-fg-muted">Bridge from</span>
              <span className="rounded bg-accent/15 px-1.5 py-0.5 font-mono text-accent">
                {bridgeAnchor.name}
              </span>
              <span className="text-fg-faint">— click Bridge on a second node</span>
              <button
                type="button"
                onClick={() => setBridgeAnchor(null)}
                className="ml-auto text-fg-faint hover:text-fg"
                title="Cancel bridge"
              >
                <LuX className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
          {(steerToward.length > 0 || steerAway.length > 0) && (
            <div className="flex flex-wrap items-center gap-1.5">
              <LuSparkles className="h-3.5 w-3.5 text-accent" />
              <span className="text-fg-muted">Steer:</span>
              {steerToward.map((x) => (
                <span
                  key={`t-${x.id}`}
                  className="inline-flex items-center gap-1 rounded bg-ok/15 px-1.5 py-0.5 font-mono text-[10px] text-ok"
                >
                  <LuPlus className="h-2.5 w-2.5" />
                  {x.name}
                  <button
                    type="button"
                    onClick={() => setSteerToward((p) => p.filter((i) => i.id !== x.id))}
                    className="hover:opacity-70"
                  >
                    ×
                  </button>
                </span>
              ))}
              {steerAway.map((x) => (
                <span
                  key={`a-${x.id}`}
                  className="inline-flex items-center gap-1 rounded bg-danger/15 px-1.5 py-0.5 font-mono text-[10px] text-danger"
                >
                  <LuMinus className="h-2.5 w-2.5" />
                  {x.name}
                  <button
                    type="button"
                    onClick={() => setSteerAway((p) => p.filter((i) => i.id !== x.id))}
                    className="hover:opacity-70"
                  >
                    ×
                  </button>
                </span>
              ))}
              <label className="ml-auto flex items-center gap-1 text-[10px] text-fg-faint">
                β
                <input
                  type="number"
                  step={0.1}
                  min={0}
                  max={2}
                  value={steerBeta}
                  onChange={(e) => setSteerBeta(Number(e.target.value) || 0.65)}
                  className="w-12 rounded border border-line bg-surface px-1 py-0.5 font-mono text-[10px] text-fg"
                />
              </label>
              <button
                type="button"
                disabled={searching || steerToward.length === 0}
                onClick={() => void runSteer()}
                className="rounded bg-accent px-2 py-0.5 text-[10px] font-medium text-white disabled:opacity-40"
              >
                Run Steer
              </button>
              <button
                type="button"
                onClick={() => {
                  setSteerToward([]);
                  setSteerAway([]);
                }}
                className="text-[10px] text-fg-faint hover:text-fg"
              >
                Clear
              </button>
            </div>
          )}
        </div>
      )}

      {/* SUBTAB: 2D MAP & NAVIGATE */}
      {subTab === "explore" && (
        <>
          <div className="overflow-hidden rounded-xl border border-line bg-canvas/80">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line/70 px-3 py-1.5 text-[11px]">
              <span className="flex items-center gap-1.5 font-medium text-fg-muted">
                <LuNetwork className="h-3.5 w-3.5 text-accent" />
                2D Vector Space (PCA projection)
              </span>
              <div className="flex items-center gap-2 text-[10px] text-fg-faint">
                {clusterFilter && (
                  <button
                    type="button"
                    onClick={() => setClusterFilter(null)}
                    className="rounded bg-accent/15 px-1.5 py-0.5 text-accent"
                  >
                    Cluster {clusterFilter} ×
                  </button>
                )}
                <label className="flex cursor-pointer items-center gap-1">
                  <input
                    type="checkbox"
                    checked={showEdges}
                    onChange={(e) => setShowEdges(e.target.checked)}
                    className="accent-accent"
                  />
                  Edges
                </label>
              </div>
            </div>

            {loadingMap ? (
              <div className="flex h-44 items-center justify-center gap-2 text-xs text-fg-subtle">
                <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Projecting vector space…
              </div>
            ) : points.length === 0 ? (
              <div className="flex h-40 flex-col items-center justify-center gap-2 px-4 text-center text-xs text-fg-subtle">
                <p>No semantic vectors indexed for this workspace yet.</p>
                <button
                  type="button"
                  disabled={indexing || !workspace}
                  onClick={() => void runIndex(false)}
                  className={primaryCls}
                >
                  <LuDatabase className="h-3.5 w-3.5" /> Index workspace now
                </button>
              </div>
            ) : (
              <div className="relative">
                <svg
                  viewBox={`0 0 ${W} ${H}`}
                  className="block w-full select-none"
                  role="img"
                  aria-label="2D PCA projection of workspace semantic vector space"
                >
                  {/* Subtle coordinate crosshair */}
                  <line
                    x1={PAD}
                    y1={H / 2}
                    x2={W - PAD}
                    y2={H / 2}
                    stroke="currentColor"
                    className="text-line/40"
                    strokeDasharray="3 3"
                  />
                  <line
                    x1={W / 2}
                    y1={PAD}
                    x2={W / 2}
                    y2={H - PAD}
                    stroke="currentColor"
                    className="text-line/40"
                    strokeDasharray="3 3"
                  />

                  {/* Structural / Memory Graph Edges */}
                  {showEdges &&
                    (mapData?.graphEdges || []).map((e, i) => {
                      const a = pointById.get(e.src);
                      const b = pointById.get(e.dst);
                      if (!a || !b) return null;
                      if (clusterFilter && a.cluster !== clusterFilter && b.cluster !== clusterFilter) {
                        return null;
                      }
                      const touchesSelected = selectedId === e.src || selectedId === e.dst;
                      const isMemoryEdge = e.relation === "touched_in_turn";
                      return (
                        <line
                          key={`${e.src}-${e.dst}-${i}`}
                          x1={toX(a.x)}
                          y1={toY(a.y)}
                          x2={toX(b.x)}
                          y2={toY(b.y)}
                          stroke={isMemoryEdge ? "#f59e0b" : touchesSelected ? "#60a5fa" : "currentColor"}
                          strokeOpacity={touchesSelected ? 0.75 : isMemoryEdge ? 0.45 : 0.14}
                          strokeWidth={touchesSelected ? 1.5 : 0.8}
                          strokeDasharray={isMemoryEdge ? "3 2" : undefined}
                          className={touchesSelected || isMemoryEdge ? "" : "text-fg-faint"}
                        />
                      );
                    })}

                  {/* Visual Bridge Line */}
                  {navResult?.bridgePair &&
                    (() => {
                      const a = pointById.get(navResult.bridgePair[0]);
                      const b = pointById.get(navResult.bridgePair[1]);
                      if (!a || !b) return null;
                      return (
                        <line
                          x1={toX(a.x)}
                          y1={toY(a.y)}
                          x2={toX(b.x)}
                          y2={toY(b.y)}
                          stroke="#f472b6"
                          strokeWidth={2}
                          strokeDasharray="5 3"
                          strokeOpacity={0.9}
                        />
                      );
                    })()}

                  {/* Cluster centroid labels */}
                  {(mapData?.clusters || []).map((c) => {
                    if (c.cx === undefined || c.cy === undefined) return null;
                    if (clusterFilter && clusterFilter !== c.cluster) return null;
                    const shortLabel = c.label.split(" / ").slice(0, 2).join(" / ");
                    return (
                      <text
                        key={`lbl-${c.cluster}`}
                        x={toX(c.cx)}
                        y={toY(c.cy) - 8}
                        textAnchor="middle"
                        fontSize={9}
                        fill={clusterColor(c.cluster)}
                        fillOpacity={0.8}
                        className="pointer-events-none font-mono"
                      >
                        {shortLabel}
                      </text>
                    );
                  })}

                  {/* Vector Space Points */}
                  {visiblePoints.map((p) => {
                    const cx = toX(p.x);
                    const cy = toY(p.y);
                    const isSel = selectedId === p.id;
                    const isHit = hitIdSet.has(p.id);
                    const isChatActive = activeSet.has(p.id);
                    const isToward = towardIdSet.has(p.id);
                    const isAway = awayIdSet.has(p.id);
                    const isBridgeEnd =
                      bridgeAnchor?.id === p.id ||
                      navResult?.bridgePair?.includes(p.id) ||
                      false;
                    const fill = clusterColor(p.cluster);
                    const dimmed =
                      hitIdSet.size > 0 && !isHit && !isSel && !isToward && !isAway && !isBridgeEnd;
                    const r = isSel ? 6 : isHit || isBridgeEnd || isChatActive ? 4.8 : 3.4;

                    return (
                      <g
                        key={p.id}
                        transform={`translate(${cx},${cy})`}
                        className="cursor-pointer"
                        onMouseEnter={() => setHovered(p)}
                        onMouseLeave={() => setHovered((cur) => (cur?.id === p.id ? null : cur))}
                        onClick={() => void runExpand(p.id)}
                      >
                        {(isSel || isChatActive || isToward || isAway || isBridgeEnd) && (
                          <circle
                            r={r + 3.5}
                            fill="none"
                            stroke={
                              isAway
                                ? "#f87171"
                                : isToward
                                  ? "#34d399"
                                  : isBridgeEnd
                                    ? "#f472b6"
                                    : "#ffffff"
                            }
                            strokeWidth={isSel ? 1.8 : 1.3}
                            strokeOpacity={0.85}
                          />
                        )}
                        {p.kind === "memory_turn" ? (
                          <polygon
                            points={`0,${-r - 1} ${r + 1},0 0,${r + 1} ${-r - 1},0`}
                            fill={fill}
                            fillOpacity={dimmed ? 0.25 : 0.95}
                          />
                        ) : (
                          <circle
                            r={r}
                            fill={fill}
                            fillOpacity={dimmed ? 0.2 : 0.9}
                          />
                        )}
                      </g>
                    );
                  })}
                </svg>

                {/* Hover bar */}
                <div className="flex min-h-[26px] items-center justify-between gap-2 border-t border-line/60 bg-surface/50 px-3 py-1 text-[10px]">
                  {hovered ? (
                    <>
                      <span className="truncate font-mono text-fg">
                        <span className="text-accent">{hovered.id}</span> · {hovered.kind}{" "}
                        <strong>{hovered.name}</strong> ({hovered.filePath}:L{hovered.lines[0]})
                      </span>
                      <span className="shrink-0 font-mono text-fg-faint">
                        ({hovered.x.toFixed(2)}, {hovered.y.toFixed(2)})
                      </span>
                    </>
                  ) : (
                    <span className="text-fg-faint">
                      Click any point to expand · ◆ = memory turn · {points.length} plotted
                    </span>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Cluster quick filter pills */}
          {mapData && mapData.clusters.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {mapData.clusters.map((c) => {
                const active = clusterFilter === c.cluster;
                return (
                  <button
                    key={c.cluster}
                    type="button"
                    onClick={() => setClusterFilter(active ? null : c.cluster)}
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] transition ${
                      active
                        ? "border-accent bg-accent/15 text-accent"
                        : "border-line bg-surface/60 text-fg-muted hover:text-fg"
                    }`}
                  >
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: clusterColor(c.cluster) }}
                    />
                    <span className="max-w-[11rem] truncate">{c.label}</span>
                    <span className="font-mono text-[9px] text-fg-faint">{c.nodeCount}</span>
                  </button>
                );
              })}
            </div>
          )}

          {/* Navigation / Search Results */}
          {navResult && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-fg-muted">{navResult.label}</span>
                <button
                  type="button"
                  onClick={() => setNavResult(null)}
                  className="text-[11px] text-fg-faint hover:text-fg"
                >
                  Clear
                </button>
              </div>
              {navResult.mode === "graph" ? (
                <div className="space-y-2">
                  <div>
                    <p className="mb-1 text-[10px] font-medium uppercase tracking-wider text-fg-faint">
                      Outgoing ({navResult.outgoing?.length || 0})
                    </p>
                    {(navResult.outgoing || []).length > 0 ? (
                      <div className="space-y-1">
                        {(navResult.outgoing || []).map((h) => renderHitRow(h, "→"))}
                      </div>
                    ) : (
                      <p className="text-[11px] text-fg-faint">No outgoing edges.</p>
                    )}
                  </div>
                  <div>
                    <p className="mb-1 text-[10px] font-medium uppercase tracking-wider text-fg-faint">
                      Incoming ({navResult.incoming?.length || 0})
                    </p>
                    {(navResult.incoming || []).length > 0 ? (
                      <div className="space-y-1">
                        {(navResult.incoming || []).map((h) => renderHitRow(h, "←"))}
                      </div>
                    ) : (
                      <p className="text-[11px] text-fg-faint">No incoming edges.</p>
                    )}
                  </div>
                </div>
              ) : navResult.hits.length > 0 ? (
                <div className="space-y-1">{navResult.hits.map((h) => renderHitRow(h))}</div>
              ) : (
                <p className="text-xs text-fg-faint">No matching nodes found.</p>
              )}
            </div>
          )}
        </>
      )}

      {/* SUBTAB: CLUSTERS */}
      {subTab === "clusters" && (
        <div className="space-y-2">
          {mapData && mapData.clusters.length > 0 ? (
            <div className={`grid gap-2 ${compact ? "grid-cols-1" : "sm:grid-cols-2"}`}>
              {mapData.clusters.map((c) => (
                <div
                  key={c.cluster}
                  className="rounded-lg border border-line bg-surface/60 p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 font-medium text-fg">
                      <span
                        className="h-2.5 w-2.5 rounded-full"
                        style={{ backgroundColor: clusterColor(c.cluster) }}
                      />
                      {c.label}
                    </span>
                    <span className="font-mono text-[10px] text-fg-faint">
                      {c.nodeCount} · coh {c.cohesion}
                    </span>
                  </div>
                  <p className="mt-0.5 font-mono text-[10px] text-fg-faint">{c.primaryDir}</p>
                  <div className="mt-1.5 space-y-0.5">
                    {c.representatives.map((r) => (
                      <div key={r.id} className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => void runExpand(r.id)}
                          className="flex min-w-0 flex-1 items-center gap-1.5 truncate rounded px-1 py-0.5 text-left font-mono text-[10px] text-fg-muted hover:bg-fg/10 hover:text-fg"
                        >
                          <span className="text-accent">{r.id}</span>
                          <span className="truncate">{r.name}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void runNear(r.id, r.name)}
                          className="rounded px-1 py-0.5 text-[9px] text-fg-faint hover:bg-fg/10 hover:text-fg"
                        >
                          Near
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="py-4 text-center text-xs text-fg-faint">
              Click Index &amp; Map to compute conceptual clusters.
            </p>
          )}
        </div>
      )}

      {/* SUBTAB: MEMORY & COMPACTIONS */}
      {subTab === "memory" && (
        <div className="space-y-3">
          {sessionId && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void loadMemory(recallQuery);
              }}
              className="flex gap-1.5"
            >
              <input
                value={recallQuery}
                onChange={(e) => setRecallQuery(e.target.value)}
                placeholder="Recall archived conversation turns…"
                className={inputCls}
              />
              <button type="submit" disabled={loadingMemory} className={primaryCls}>
                Recall
              </button>
            </form>
          )}

          {loadingMemory ? (
            <p className="flex items-center gap-2 text-xs text-fg-subtle">
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading semantic memory…
            </p>
          ) : (
            <>
              {recallData && recallData.turns.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-[11px] font-medium text-fg-muted">
                    Archived Memory Turns ({recallData.turns.length})
                  </p>
                  {recallData.turns.map((t) => (
                    <div
                      key={t.id}
                      className="rounded-lg border border-warn/25 bg-surface/70 p-2 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => void runExpand(t.id)}
                          className="font-mono text-[10px] text-warn hover:underline"
                        >
                          {t.id} · C{t.compactionSeq}
                        </button>
                        <span className="font-mono text-[10px] text-fg-faint">
                          score {t.score.toFixed(3)}
                        </span>
                      </div>
                      <p className="mt-0.5 text-xs text-fg">{t.signature}</p>
                      {t.linkedSymbols.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap gap-1">
                          {t.linkedSymbols.map((s) => (
                            <button
                              key={s.id}
                              type="button"
                              onClick={() => void runExpand(s.id)}
                              className="rounded border border-line bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-accent hover:border-accent/40"
                            >
                              {s.id} ({s.name})
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              <div className="space-y-1.5">
                <p className="flex items-center gap-1.5 text-[11px] font-medium text-fg-muted">
                  <LuGitBranch className="h-3.5 w-3.5 text-accent" />
                  Semantic Compactions ({compactions.length})
                </p>
                {compactions.length === 0 ? (
                  <p className="text-xs text-fg-faint">
                    No semantic compactions recorded{sessionId ? " in this session" : ""} yet.
                  </p>
                ) : (
                  compactions.map((c) => (
                    <details
                      key={c.id}
                      className="rounded-lg border border-line bg-surface/60 p-2 text-xs"
                    >
                      <summary className="flex cursor-pointer items-center justify-between gap-2 text-fg">
                        <span className="font-medium">
                          Compaction #{c.seq} <span className="font-mono text-[10px] text-fg-faint">{c.id}</span>
                        </span>
                        <span className="font-mono text-[10px] text-fg-faint">
                          {c.tokens_before.toLocaleString()} tok · {(c.workingSet || []).length} anchors
                        </span>
                      </summary>
                      {(c.workingSet || []).length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1">
                          {(c.workingSet || []).slice(0, 12).map((w) => (
                            <button
                              key={w.id}
                              type="button"
                              onClick={() => void runExpand(w.id)}
                              className="rounded border border-line bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-accent hover:border-accent/40"
                            >
                              {w.id} {w.name}
                            </button>
                          ))}
                        </div>
                      )}
                      <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-canvas p-2 font-mono text-[10px] text-fg-muted">
                        {c.summary_md}
                      </pre>
                    </details>
                  ))
                )}
              </div>
            </>
          )}
        </div>
      )}

      {/* Progressive Zoom Drawer (signature / skeleton / full + pagination) */}
      {expanded && (
        <div className="rounded-xl border border-accent/35 bg-canvas p-3">
          <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="font-mono text-accent">{expanded.id}</span>
            <span className="font-medium text-fg">{expanded.name}</span>
            <span className="font-mono text-[10px] text-fg-faint">
              {expanded.filePath}:L{(expanded.shownRange || expanded.lines)[0]}-
              {(expanded.shownRange || expanded.lines)[1]}
            </span>
            <div className="ml-auto flex items-center gap-1">
              {(["signature", "skeleton", "full"] as const).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  disabled={expanding}
                  onClick={() => void runExpand(expanded.id, lvl)}
                  className={`rounded px-1.5 py-0.5 text-[10px] capitalize transition ${
                    expandLevel === lvl
                      ? "bg-accent/20 text-accent"
                      : "text-fg-faint hover:bg-fg/10 hover:text-fg"
                  }`}
                >
                  {lvl}
                </button>
              ))}
              {onOpenFile && expanded.filePath && expanded.filePath !== "conversation" && (
                <button
                  type="button"
                  onClick={() => onOpenFile(expanded.filePath)}
                  title="Open file in Files panel"
                  className="inline-flex items-center gap-0.5 rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
                >
                  <LuExternalLink className="h-2.5 w-2.5" /> File
                </button>
              )}
              <button
                type="button"
                onClick={() => setExpanded(null)}
                className="rounded p-0.5 text-fg-faint hover:text-fg"
                title="Close"
              >
                <LuX className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="mb-2 flex flex-wrap items-center gap-1">
            <button
              type="button"
              onClick={() => void runNear(expanded.id, expanded.name)}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
            >
              Near
            </button>
            <button
              type="button"
              onClick={() => void handleBridgePick(expanded.id, expanded.name)}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
            >
              {bridgeAnchor && bridgeAnchor.id !== expanded.id ? "Bridge →" : "Bridge"}
            </button>
            <button
              type="button"
              onClick={() => void runGraph(expanded.id, expanded.name)}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:text-fg"
            >
              Graph
            </button>
            <button
              type="button"
              onClick={() => addSteer("toward", expanded.id, expanded.name)}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ok hover:bg-ok/10"
            >
              + Toward
            </button>
            <button
              type="button"
              onClick={() => addSteer("away", expanded.id, expanded.name)}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-danger hover:bg-danger/10"
            >
              − Away
            </button>
            <span className="ml-auto font-mono text-[10px] text-fg-faint">
              ~{expanded.tokensEst} tok
            </span>
          </div>

          <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-lg bg-surface/60 p-2 font-mono text-[11px] leading-relaxed text-fg-muted">
            {expanded.text}
          </pre>

          {expanded.hasMore && expanded.nextStartLine && (
            <div className="mt-2 flex justify-end">
              <button
                type="button"
                disabled={expanding}
                onClick={() => void runExpand(expanded.id, "full", expanded.nextStartLine)}
                className="rounded-lg border border-line px-2 py-1 text-[11px] text-accent hover:bg-accent/10"
              >
                Next lines (from L{expanded.nextStartLine}) →
              </button>
            </div>
          )}
        </div>
      )}
      </div>
    </div>
  );
}
