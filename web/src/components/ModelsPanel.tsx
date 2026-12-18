import { useEffect, useMemo, useRef, useState } from "react";
import {
  LuCheck,
  LuChevronDown,
  LuChevronRight,
  LuCircleAlert,
  LuCpu,
  LuKeyRound,
  LuPlus,
  LuRadar,
  LuRefreshCw,
  LuServer,
  LuSparkles,
  LuTrash2,
} from "react-icons/lu";
import {
  api,
  type CustomProviderModel,
  type ModelsOverview,
  type PiModel,
  type ProviderOverview,
} from "../api";
import { invalidateModelCatalogueCache } from "./ComposerBar";
import {
  authBadgeMeta,
  defaultAuthHeaderForApi,
  inferProviderIdFromUrl,
  mergeScannedModels,
  parseCustomModelsText,
  serializeCustomModels,
} from "../models-config";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const btnCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg transition hover:bg-fg/10 disabled:opacity-40";
const primaryCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/25 transition hover:bg-accent/20 disabled:opacity-40";

const CUSTOM_APIS = [
  { id: "openai-completions", label: "OpenAI Chat Completions (/v1/chat/completions)" },
  { id: "openai-responses", label: "OpenAI Responses (/v1/responses)" },
  { id: "anthropic-messages", label: "Anthropic Messages (/v1/messages)" },
  { id: "google-generative-ai", label: "Google Generative AI" },
];

function formatCtx(tokens?: number): string {
  if (!tokens || tokens <= 0) return "";
  if (tokens >= 1_000_000 && tokens % 1_000_000 === 0) return `${tokens / 1_000_000}M ctx`;
  if (tokens >= 1000) return `${Math.round(tokens / 1000)}k ctx`;
  return `${tokens} ctx`;
}

export function ModelsPanel({ onError }: { onError: (msg: string) => void }) {
  const [data, setData] = useState<ModelsOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [showUnconfigured, setShowUnconfigured] = useState(false);

  // Inline API-key editor
  const [keyEditing, setKeyEditing] = useState<string | null>(null);
  const [keyDraft, setKeyDraft] = useState("");
  const [confirmRemoveCred, setConfirmRemoveCred] = useState<string | null>(null);

  // Custom provider editor (new or edit)
  const [customOpen, setCustomOpen] = useState(false);
  const [customEditId, setCustomEditId] = useState<string | null>(null);
  const [cId, setCId] = useState("");
  const [cName, setCName] = useState("");
  const [cBaseUrl, setCBaseUrl] = useState("");
  const [cApi, setCApi] = useState("openai-completions");
  const [cApiKey, setCApiKey] = useState("");
  const [cClearKey, setCClearKey] = useState(false);
  const [cAuthHeader, setCAuthHeader] = useState(true);
  const [cAuthTouched, setCAuthTouched] = useState(false);
  const [cModelsText, setCModelsText] = useState("");
  const [scanNote, setScanNote] = useState<{ text: string; error: boolean } | null>(null);
  const customFormRef = useRef<HTMLFormElement>(null);

  const load = async (refresh = false) => {
    if (refresh) setRefreshing(true);
    try {
      const res = await api.modelsOverview({ refresh });
      setData(res);
      setExpanded((prev) => {
        if (Object.keys(prev).length > 0) return prev;
        const init: Record<string, boolean> = {};
        for (const p of res.providers) {
          if (p.configured && (p.isDefault || p.modelCount <= 25)) init[p.id] = true;
        }
        return init;
      });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void load(false);
  }, []);

  const modelsByProvider = useMemo(() => {
    const map = new Map<string, PiModel[]>();
    for (const m of data?.models ?? []) {
      const list = map.get(m.provider) ?? [];
      list.push(m);
      map.set(m.provider, list);
    }
    return map;
  }, [data?.models]);

  const query = filter.trim().toLowerCase();

  const matchesFilter = (p: ProviderOverview): boolean => {
    if (!query) return true;
    if (`${p.id} ${p.name} ${p.authDetail}`.toLowerCase().includes(query)) return true;
    const pModels = modelsByProvider.get(p.id) ?? [];
    return pModels.some((m) => `${m.id} ${m.name}`.toLowerCase().includes(query));
  };

  const configuredProviders = useMemo(
    () => (data?.providers ?? []).filter((p) => p.configured && matchesFilter(p)),
    [data?.providers, modelsByProvider, query]
  );

  const unconfiguredProviders = useMemo(
    () => (data?.providers ?? []).filter((p) => !p.configured && matchesFilter(p)),
    [data?.providers, modelsByProvider, query]
  );

  const openCustomForm = (existing?: ProviderOverview) => {
    setScanNote(null);
    if (existing?.customConfig) {
      setCustomEditId(existing.id);
      setCId(existing.id);
      setCName(existing.customConfig.name);
      setCBaseUrl(existing.customConfig.baseUrl);
      setCApi(existing.customConfig.api || "openai-completions");
      setCApiKey("");
      setCClearKey(false);
      setCAuthHeader(existing.customConfig.authHeader);
      setCAuthTouched(true);
      setCModelsText(serializeCustomModels(existing.customConfig.models));
    } else {
      setCustomEditId(null);
      setCId("");
      setCName("");
      setCBaseUrl("");
      setCApi("openai-completions");
      setCApiKey("");
      setCClearKey(false);
      setCAuthHeader(true);
      setCAuthTouched(false);
      setCModelsText("");
    }
    setCustomOpen(true);
    setTimeout(() => customFormRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }), 0);
  };

  const runCustomScan = async (opts?: {
    provider?: string;
    baseUrl?: string;
    api?: string;
    apiKey?: string;
    clearApiKey?: boolean;
    authHeader?: boolean;
    existingModels?: CustomProviderModel[];
  }) => {
    const url = (opts?.baseUrl ?? cBaseUrl).trim();
    if (!url) {
      setScanNote({ text: "Enter a Base URL before scanning.", error: true });
      return;
    }
    setBusyKey("custom:scan");
    setScanNote(null);
    try {
      const targetProvider = opts?.provider ?? customEditId ?? undefined;
      const keyVal = (opts?.apiKey ?? cApiKey).trim();
      const res = await api.scanCustomProvider({
        ...(targetProvider ? { provider: targetProvider } : {}),
        baseUrl: url,
        api: opts?.api ?? cApi,
        ...(keyVal ? { apiKey: keyVal } : {}),
        ...((opts?.clearApiKey ?? cClearKey) ? { clearApiKey: true } : {}),
        authHeader: opts?.authHeader ?? cAuthHeader,
      });
      if (!targetProvider) {
        setCId((prev) => prev.trim() || inferProviderIdFromUrl(url));
      }
      const existing = opts?.existingModels ?? parseCustomModelsText(cModelsText);
      const merged = mergeScannedModels(existing, res.models);
      if (merged.models.length > 0) {
        setCModelsText(serializeCustomModels(merged.models));
      }
      setScanNote({
        text:
          res.count === 0
            ? `Connected to ${res.endpoint}, but 0 models were returned.`
            : `Scanned ${res.count} ${res.count === 1 ? "model" : "models"} from ${res.endpoint} (${merged.added} new, ${merged.updated} updated).`,
        error: res.count === 0 && merged.models.length === 0,
      });
    } catch (e) {
      setScanNote({ text: (e as Error).message, error: true });
    } finally {
      setBusyKey(null);
    }
  };

  const scanExistingCustom = (existing: ProviderOverview) => {
    openCustomForm(existing);
    if (existing.customConfig?.baseUrl) {
      void runCustomScan({
        provider: existing.id,
        baseUrl: existing.customConfig.baseUrl,
        api: existing.customConfig.api || "openai-completions",
        authHeader: existing.customConfig.authHeader,
        existingModels: existing.customConfig.models,
      });
    }
  };

  const saveKey = async (providerId: string) => {
    if (!keyDraft.trim()) return;
    setBusyKey(`key:${providerId}`);
    try {
      const next = await api.saveModelCredential(providerId, keyDraft.trim());
      setData(next);
      invalidateModelCatalogueCache();
      setKeyEditing(null);
      setKeyDraft("");
      setExpanded((prev) => ({ ...prev, [providerId]: true }));
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  const removeKey = async (providerId: string) => {
    setBusyKey(`del-key:${providerId}`);
    try {
      const next = await api.deleteModelCredential(providerId);
      setData(next);
      invalidateModelCatalogueCache();
      setConfirmRemoveCred(null);
      if (keyEditing === providerId) {
        setKeyEditing(null);
        setKeyDraft("");
      }
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  const saveCustom = async (e: React.FormEvent) => {
    e.preventDefault();
    const models = parseCustomModelsText(cModelsText);
    if (!models.length) {
      onError("Enter at least one model (one per line: modelId | Display Name | 128000 | 16384 | reasoning)");
      return;
    }
    setBusyKey("custom:save");
    try {
      const next = await api.saveCustomProvider((customEditId || cId).trim(), {
        name: cName.trim() || undefined,
        baseUrl: cBaseUrl.trim(),
        api: cApi,
        ...(cApiKey.trim() ? { apiKey: cApiKey.trim() } : {}),
        ...(cClearKey ? { clearApiKey: true } : {}),
        authHeader: cAuthHeader,
        models,
      });
      setData(next);
      invalidateModelCatalogueCache();
      setCustomOpen(false);
      setExpanded((prev) => ({ ...prev, [(customEditId || cId).trim()]: true }));
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  const removeCustom = async (providerId: string) => {
    setBusyKey(`del-custom:${providerId}`);
    try {
      const next = await api.deleteCustomProvider(providerId);
      setData(next);
      invalidateModelCatalogueCache();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  const setDefaultModel = async (providerId: string, modelId: string) => {
    setBusyKey(`default:${providerId}/${modelId}`);
    try {
      await api.saveSettings({ provider: providerId, model: modelId });
      await load(false);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  if (loading || !data) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Inspecting providers &amp; models…
      </p>
    );
  }

  const defProv = data.defaults.settings.provider;
  const defModel = data.defaults.settings.model;

  const renderProviderCard = (p: ProviderOverview) => {
    const badge = authBadgeMeta(p);
    const pModels = modelsByProvider.get(p.id) ?? [];
    const filteredModels = query
      ? pModels.filter(
          (m) =>
            `${m.id} ${m.name}`.toLowerCase().includes(query) ||
            `${p.id} ${p.name}`.toLowerCase().includes(query)
        )
      : pModels;
    const isExpanded = Boolean(expanded[p.id] || (query && filteredModels.length > 0));
    const editingKey = keyEditing === p.id;

    return (
      <div key={p.id} className="rounded-xl border border-line bg-raised/40 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setExpanded((prev) => ({ ...prev, [p.id]: !prev[p.id] }))}
            className="flex min-w-0 flex-1 items-center gap-2 text-left"
          >
            {pModels.length > 0 ? (
              isExpanded ? (
                <LuChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
              ) : (
                <LuChevronRight className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
              )
            ) : (
              <LuServer className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
            )}
            <span className="truncate text-sm font-medium text-fg">{p.name}</span>
            {p.name !== p.id && (
              <span className="truncate font-mono text-[11px] text-fg-faint">{p.id}</span>
            )}
          </button>

          {p.isDefault && (
            <span className="rounded bg-accent/12 px-1.5 py-0.5 text-[10px] font-medium text-accent">
              default
            </span>
          )}
          <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${badge.cls}`}>
            {badge.label}
          </span>
          {p.modelCount > 0 && (
            <span className="rounded bg-fg/5 px-1.5 py-0.5 font-mono text-[10px] text-fg-muted">
              {p.modelCount} {p.modelCount === 1 ? "model" : "models"}
            </span>
          )}
        </div>

        <div className="mt-1.5 flex flex-wrap items-center gap-2 pl-5 text-xs text-fg-faint">
          <span className="min-w-0 flex-1 truncate">
            {p.authDetail ? `${p.authDetail} · ` : ""}
            {p.customConfig?.baseUrl ? p.customConfig.baseUrl : p.hint}
          </span>

          <div className="flex items-center gap-1.5">
            {p.canSetApiKey && (
              <button
                type="button"
                onClick={() => {
                  setKeyEditing(editingKey ? null : p.id);
                  setKeyDraft("");
                }}
                className={btnCls}
              >
                <LuKeyRound className="h-3 w-3" />
                {p.hasStoredCredential ? "Replace key" : "Set API key"}
              </button>
            )}
            {p.hasStoredCredential &&
              (p.storedCredentialType === "oauth" && confirmRemoveCred !== p.id ? (
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => setConfirmRemoveCred(p.id)}
                  title={`Disconnect ${p.id} OAuth credential from auth.json`}
                  className="rounded-lg p-1.5 text-fg-faint transition hover:bg-danger/10 hover:text-danger disabled:opacity-40"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
              ) : p.storedCredentialType === "oauth" ? (
                <>
                  <button
                    type="button"
                    disabled={busyKey !== null}
                    onClick={() => void removeKey(p.id)}
                    className="rounded-lg bg-danger/15 px-2 py-1 text-[11px] font-medium text-danger hover:bg-danger/25 disabled:opacity-40"
                  >
                    Remove OAuth?
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmRemoveCred(null)}
                    className={btnCls}
                  >
                    Cancel
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => void removeKey(p.id)}
                  title={`Remove stored ${p.id} API key from auth.json`}
                  className="rounded-lg p-1.5 text-fg-faint transition hover:bg-danger/10 hover:text-danger disabled:opacity-40"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
              ))}
            {p.source === "custom" && (
              <>
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => scanExistingCustom(p)}
                  title={`Scan models from ${p.customConfig?.baseUrl || p.id}`}
                  className={btnCls}
                >
                  <LuRadar className="h-3 w-3" />
                  Scan
                </button>
                <button type="button" onClick={() => openCustomForm(p)} className={btnCls}>
                  Edit
                </button>
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => void removeCustom(p.id)}
                  title={`Remove custom provider ${p.id}`}
                  className="rounded-lg p-1.5 text-fg-faint transition hover:bg-danger/10 hover:text-danger disabled:opacity-40"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
              </>
            )}
          </div>
        </div>

        {editingKey && (
          <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-line/70 pt-2.5 pl-5">
            <input
              type="password"
              autoFocus
              value={keyDraft}
              onChange={(e) => setKeyDraft(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void saveKey(p.id)}
              placeholder={p.placeholder || `Paste ${p.id} API key (saved to auth.json)`}
              className={`${inputCls} min-w-0 flex-1 font-mono text-xs`}
            />
            <button
              type="button"
              disabled={!keyDraft.trim() || busyKey !== null}
              onClick={() => void saveKey(p.id)}
              className={primaryCls}
            >
              {busyKey === `key:${p.id}` ? (
                <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <LuCheck className="h-3.5 w-3.5" />
              )}
              Save key
            </button>
            <button
              type="button"
              onClick={() => {
                setKeyEditing(null);
                setKeyDraft("");
              }}
              className={btnCls}
            >
              Cancel
            </button>
          </div>
        )}

        {isExpanded && filteredModels.length > 0 && (
          <ul className="mt-2.5 space-y-1 border-t border-line/70 pt-2.5 pl-5">
            {filteredModels.map((m) => {
              const isDef = defProv === m.provider && defModel === m.id;
              return (
                <li
                  key={`${m.provider}/${m.id}`}
                  className="flex flex-wrap items-center gap-2 rounded-lg bg-surface/60 px-2.5 py-1.5 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate font-medium text-fg">{m.name}</span>
                      {m.name !== m.id && (
                        <span className="truncate font-mono text-[10px] text-fg-faint">{m.id}</span>
                      )}
                    </div>
                  </div>
                  {m.contextWindow && (
                    <span className="rounded bg-fg/5 px-1.5 py-0.5 font-mono text-[10px] text-fg-subtle">
                      {formatCtx(m.contextWindow)}
                    </span>
                  )}
                  {m.reasoning && (
                    <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn">
                      thinking
                    </span>
                  )}
                  {m.input?.includes("image") && (
                    <span className="rounded bg-fg/5 px-1.5 py-0.5 text-[10px] text-fg-subtle">
                      vision
                    </span>
                  )}
                  <button
                    type="button"
                    disabled={isDef || busyKey !== null}
                    onClick={() => void setDefaultModel(m.provider, m.id)}
                    className={isDef ? primaryCls : btnCls}
                  >
                    {isDef ? (
                      <>
                        <LuCheck className="h-3 w-3" /> Default
                      </>
                    ) : busyKey === `default:${m.provider}/${m.id}` ? (
                      <LuRefreshCw className="h-3 w-3 animate-spin" />
                    ) : (
                      "Set default"
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-raised/40 px-3 py-2.5">
        <LuCpu className="h-4 w-4 shrink-0 text-accent" />
        <div className="min-w-0 flex-1 text-xs">
          <p className="font-medium text-fg">
            {configuredProviders.length} active {configuredProviders.length === 1 ? "provider" : "providers"}
            {" · "}
            {data.models.length} discovered {data.models.length === 1 ? "model" : "models"}
          </p>
          <p className="text-fg-faint">
            Default:{" "}
            <span className="font-mono text-fg-muted">
              {defProv || "pi decides"}
              {defModel ? ` / ${defModel}` : ""}
            </span>
            {data.discoveredFrom ? ` · source: ${data.discoveredFrom}` : ""}
          </p>
        </div>
        <button
          type="button"
          disabled={refreshing}
          onClick={() => void load(true)}
          className={btnCls}
        >
          <LuRefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          {refreshing ? "Probing pi…" : "Refresh from pi"}
        </button>
        <button type="button" onClick={() => openCustomForm()} className={primaryCls}>
          <LuPlus className="h-3.5 w-3.5" /> Add provider
        </button>
      </div>

      {data.discoveryError && (
        <div className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">
          <LuCircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>Live pi model probe returned an error: {data.discoveryError}</span>
        </div>
      )}

      {customOpen && (
        <form
          ref={customFormRef}
          onSubmit={saveCustom}
          className="space-y-3 rounded-xl border border-accent/30 bg-raised/50 p-4"
        >
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium text-fg">
              {customEditId ? `Edit provider "${customEditId}"` : "Add custom provider (models.json)"}
            </h3>
            <button type="button" onClick={() => setCustomOpen(false)} className={btnCls}>
              Cancel
            </button>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-xs text-fg-muted">Provider ID</span>
              <input
                required
                disabled={Boolean(customEditId)}
                value={cId}
                onChange={(e) => setCId(e.target.value)}
                placeholder="ollama / litellm / gemini-proxy"
                className={`${inputCls} mt-1 font-mono text-xs disabled:opacity-60`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">Display name</span>
              <input
                value={cName}
                onChange={(e) => setCName(e.target.value)}
                placeholder="Optional friendly label"
                className={`${inputCls} mt-1 text-xs`}
              />
            </label>
            <label className="block sm:col-span-2">
              <span className="text-xs text-fg-muted">Base URL</span>
              <input
                required
                value={cBaseUrl}
                onChange={(e) => setCBaseUrl(e.target.value)}
                placeholder="http://127.0.0.1:11434/v1  or  https://api.example.com/v1"
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">API protocol</span>
              <select
                value={cApi}
                onChange={(e) => {
                  const nextApi = e.target.value;
                  setCApi(nextApi);
                  if (!customEditId && !cAuthTouched) {
                    setCAuthHeader(defaultAuthHeaderForApi(nextApi));
                  }
                }}
                className={`${inputCls} mt-1 text-xs`}
              >
                {CUSTOM_APIS.map((a) => (
                  <option key={a.id} value={a.id} className="bg-surface text-fg">
                    {a.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">
                API key or $ENV_VAR (optional)
              </span>
              <input
                type="password"
                value={cApiKey}
                onChange={(e) => {
                  setCApiKey(e.target.value);
                  if (e.target.value) setCClearKey(false);
                }}
                placeholder="sk-...  or  $MY_API_KEY"
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-muted">
            <input
              type="checkbox"
              className="accent-accent"
              checked={cAuthHeader}
              onChange={(e) => {
                setCAuthHeader(e.target.checked);
                setCAuthTouched(true);
              }}
            />
            Send <code className="font-mono">Authorization: Bearer</code> header
          </label>
          {cAuthHeader && (cApi === "google-generative-ai" || cApi === "anthropic-messages") && (
            <p className="text-[11px] text-warn">
              {cApi === "google-generative-ai"
                ? "Google Generative AI uses x-goog-api-key natively — uncheck Authorization: Bearer unless your proxy expects Bearer auth (Google rejects Bearer API keys with 401)."
                : "Anthropic Messages uses x-api-key natively — uncheck Authorization: Bearer unless your proxy expects Bearer auth."}
            </p>
          )}

          {customEditId && (
            <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-faint">
              <input
                type="checkbox"
                className="accent-accent"
                checked={cClearKey}
                onChange={(e) => setCClearKey(e.target.checked)}
              />
              Clear stored API key on this custom provider
            </label>
          )}

          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor="custom-models-text" className="text-xs text-fg-muted">
                Models (one per line: <code className="font-mono">id | name | contextWindow | maxTokens | reasoning</code>)
              </label>
              <button
                type="button"
                disabled={!cBaseUrl.trim() || busyKey !== null}
                onClick={() => void runCustomScan()}
                className={btnCls}
              >
                <LuRadar className={`h-3.5 w-3.5 ${busyKey === "custom:scan" ? "animate-spin" : ""}`} />
                {busyKey === "custom:scan" ? "Scanning…" : "Scan from provider"}
              </button>
            </div>
            <textarea
              id="custom-models-text"
              required
              rows={4}
              value={cModelsText}
              onChange={(e) => setCModelsText(e.target.value)}
              placeholder={"qwen3:32b | Qwen 3 32B | 131072 | 16384 | reasoning\nllama3.3:70b"}
              className={`${inputCls} resize-y font-mono text-xs`}
            />
            {scanNote && (
              <p className={`text-[11px] ${scanNote.error ? "text-danger" : "text-ok"}`}>
                {scanNote.text}
              </p>
            )}
          </div>

          <div className="flex justify-end gap-2">
            <button type="submit" disabled={busyKey !== null} className={primaryCls}>
              {busyKey === "custom:save" ? (
                <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <LuCheck className="h-3.5 w-3.5" />
              )}
              Save provider
            </button>
          </div>
        </form>
      )}

      <input
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        placeholder="Filter providers or models (e.g. gemini, google-ai-ultra, qwen)…"
        className={`${inputCls} font-mono text-xs`}
      />

      <section className="space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-fg-subtle">
          Configured &amp; active providers
        </h3>
        {configuredProviders.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line px-3 py-6 text-center text-xs text-fg-subtle">
            <LuSparkles className="mx-auto mb-1.5 h-4 w-4 text-fg-faint" />
            No configured providers match. Expand built-in providers below to add an API key, or add a custom provider.
          </div>
        ) : (
          <div className="space-y-2">{configuredProviders.map(renderProviderCard)}</div>
        )}
      </section>

      {unconfiguredProviders.length > 0 && (
        <section className="space-y-2">
          <button
            type="button"
            onClick={() => setShowUnconfigured((v) => !v)}
            className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-fg-subtle hover:text-fg"
          >
            {showUnconfigured || query ? (
              <LuChevronDown className="h-3.5 w-3.5" />
            ) : (
              <LuChevronRight className="h-3.5 w-3.5" />
            )}
            Available built-in providers ({unconfiguredProviders.length})
          </button>
          {(showUnconfigured || Boolean(query)) && (
            <div className="space-y-2">{unconfiguredProviders.map(renderProviderCard)}</div>
          )}
        </section>
      )}

      <div className="rounded-xl border border-line bg-raised/30 px-3 py-2 text-[11px] text-fg-faint">
        <p>
          Credentials save to <code className="font-mono text-fg-muted">{data.defaults.piAuthPath}</code>{" "}
          and custom endpoints save to <code className="font-mono text-fg-muted">{data.defaults.piModelsPath}</code>.
          Secrets are never sent back to the browser.
        </p>
      </div>
    </div>
  );
}
