import { useEffect, useState } from "react";
import {
  LuCheck,
  LuCircleAlert,
  LuCompass,
  LuPlug,
  LuRefreshCw,
} from "react-icons/lu";
import {
  api,
  type SemanticConfig,
  type SemanticTestEmbedResult,
  type Workspace,
} from "../api";
import { VectorSpaceExplorer } from "./VectorSpaceExplorer";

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
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<SemanticTestEmbedResult | null>(null);

  // Workspace selector for the shared VectorSpaceExplorer
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [wsPath, setWsPath] = useState("");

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

  if (!cfg) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading semantic settings…
      </p>
    );
  }

  const buildPayload = () => ({
    embedBaseUrl: embedUrl,
    ...(embedKey ? { embedApiKey: embedKey } : clearKey ? { embedApiKey: null } : {}),
    embedModel,
    localDim: Number(localDim) || 256,
    semanticCompactionAllModes: compactAll,
    autoIndexOnQuery: autoIndex,
  });

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    try {
      const next = await api.saveSemanticConfig(buildPayload());
      hydrate(next);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const runTestEmbed = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.semanticTestEmbed(buildPayload());
      setTestResult(res);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="space-y-6">
      <form onSubmit={save} className="space-y-4 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-fg">
              Semantic Context Framework{" "}
              <span className="ml-1 rounded bg-accent/15 px-1.5 py-0.5 text-[10px] text-accent">
                Experimental
              </span>
            </h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Powers the <strong>Semantic (Experimental)</strong> chat mode (vector-space &amp; AST
              graph navigation instead of raw file reads), the dockable in-chat{" "}
              <strong>Vector Space</strong> panel, and semantic conversation compaction. Active
              embedder: <code className="font-mono text-fg-muted">{cfg.activeProvider}</code>.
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
              onChange={(e) => {
                setEmbedUrl(e.target.value);
                setTestResult(null);
              }}
              placeholder="http://10.0.0.157:8080  or  http://127.0.0.1:11434  or  https://api.openai.com"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Embedding model</span>
            <input
              value={embedModel}
              onChange={(e) => {
                setEmbedModel(e.target.value);
                setTestResult(null);
              }}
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
                setTestResult(null);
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

        <div className="flex flex-wrap items-center gap-2">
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

          <button
            type="button"
            disabled={testing}
            onClick={() => void runTestEmbed()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs text-fg-muted transition hover:text-fg disabled:opacity-40"
          >
            {testing ? (
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <LuPlug className="h-3.5 w-3.5" />
            )}
            {testing ? "Testing…" : "Test embeddings"}
          </button>
        </div>

        {testResult && (
          <div
            className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
              testResult.ok
                ? "border-ok/30 bg-ok/10 text-ok"
                : "border-danger/30 bg-danger/10 text-danger"
            }`}
          >
            {testResult.ok ? (
              <LuCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            ) : (
              <LuCircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            )}
            <div className="min-w-0 flex-1">
              <p>{testResult.ok ? testResult.message : testResult.error}</p>
              <p className="mt-0.5 font-mono text-[10px] opacity-80">
                provider={testResult.provider} · dim={testResult.dim} · {testResult.latencyMs}ms
              </p>
            </div>
          </div>
        )}
      </form>

      {/* Live Workspace Vector Explorer */}
      <section className="space-y-3 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-sm font-medium text-fg">
              <LuCompass className="h-4 w-4 text-accent" /> Workspace Vector Explorer
            </h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Index a workspace, explore its 2D PCA vector map, run hybrid search, vector{" "}
              <strong>Near / Bridge / Steer</strong>, AST <strong>Graph</strong>, and inspect
              semantic compactions.
            </p>
          </div>
        </div>

        <select
          value={wsPath}
          onChange={(e) => setWsPath(e.target.value)}
          aria-label="Workspace to explore"
          className={`${inputCls} text-xs`}
        >
          {workspaces.map((w) => (
            <option key={w.path} value={w.path} className="bg-surface text-fg">
              {w.name} ({w.path})
            </option>
          ))}
        </select>

        {wsPath && <VectorSpaceExplorer workspace={wsPath} onError={onError} />}
      </section>
    </div>
  );
}
