import type { CustomProviderModel, PiModel, ProviderOverview } from "./api";

export const MAX_FILTERED_MODELS = 500;

export function filterCatalogueModels<T extends Pick<PiModel, "provider" | "id" | "name">>(
  models: T[],
  query: string,
  limit: number = MAX_FILTERED_MODELS
): { visible: T[]; totalMatches: number } {
  const q = query.trim().toLowerCase();
  const matched = q
    ? models.filter((m) => `${m.provider} ${m.id} ${m.name}`.toLowerCase().includes(q))
    : models;
  return {
    visible: matched.slice(0, limit),
    totalMatches: matched.length,
  };
}

export function authBadgeMeta(p: Pick<ProviderOverview, "authStatus" | "oauthExpired">): {
  label: string;
  cls: string;
} {
  if (p.authStatus === "oauth") {
    return p.oauthExpired
      ? { label: "OAuth expired", cls: "bg-warn/12 text-warn" }
      : { label: "OAuth", cls: "bg-ok/12 text-ok" };
  }
  if (p.authStatus === "api_key") return { label: "API key", cls: "bg-ok/12 text-ok" };
  if (p.authStatus === "env") return { label: "Env key", cls: "bg-ok/12 text-ok" };
  if (p.authStatus === "adc") return { label: "gcloud ADC", cls: "bg-ok/12 text-ok" };
  if (p.authStatus === "extension") return { label: "Extension", cls: "bg-accent/12 text-accent" };
  if (p.authStatus === "no_auth") return { label: "Local / no auth", cls: "bg-ok/12 text-ok" };
  return { label: "Not configured", cls: "bg-fg/5 text-fg-faint" };
}

export function parseCustomModelsText(text: string): CustomProviderModel[] {
  const rows: CustomProviderModel[] = [];
  for (const rawLine of text.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    const [idPart, namePart, ctxPart, maxPart, flagsPart] = line.split("|").map((s) => s.trim());
    if (!idPart) continue;
    const item: CustomProviderModel = {
      id: idPart,
      name: namePart || idPart,
      reasoning: Boolean(flagsPart && /reason/i.test(flagsPart)),
    };
    if (ctxPart) {
      const n = Number(ctxPart);
      if (Number.isFinite(n)) item.contextWindow = n;
    }
    if (maxPart) {
      const n = Number(maxPart);
      if (Number.isFinite(n)) item.maxTokens = n;
    }
    rows.push(item);
  }
  return rows;
}

export function serializeCustomModels(models: CustomProviderModel[]): string {
  return models
    .map((m) => {
      const parts = [m.id, m.name && m.name !== m.id ? m.name : ""];
      if (m.contextWindow || m.maxTokens || m.reasoning) {
        parts.push(m.contextWindow ? String(m.contextWindow) : "");
        parts.push(m.maxTokens ? String(m.maxTokens) : "");
        parts.push(m.reasoning ? "reasoning" : "");
      }
      while (parts.length > 1 && !parts[parts.length - 1]) parts.pop();
      return parts.join(" | ");
    })
    .join("\n");
}

export function defaultAuthHeaderForApi(api: string): boolean {
  return api !== "google-generative-ai" && api !== "anthropic-messages";
}

/** Merge scanned provider models into existing definitions without dropping custom overrides. */
export function mergeScannedModels(
  existing: CustomProviderModel[],
  scanned: CustomProviderModel[]
): { models: CustomProviderModel[]; added: number; updated: number } {
  const byId = new Map<string, number>();
  const out: CustomProviderModel[] = existing.map((m, idx) => {
    byId.set(m.id, idx);
    return { ...m };
  });

  let added = 0;
  let updated = 0;
  for (const s of scanned) {
    const id = (s.id || "").trim();
    if (!id) continue;
    const idx = byId.get(id);
    if (idx === undefined) {
      byId.set(id, out.length);
      out.push({
        id,
        name: s.name || id,
        reasoning: Boolean(s.reasoning),
        ...(s.contextWindow ? { contextWindow: s.contextWindow } : {}),
        ...(s.maxTokens ? { maxTokens: s.maxTokens } : {}),
        ...(s.input?.length ? { input: s.input } : {}),
      });
      added++;
      continue;
    }

    const cur = out[idx];
    let changed = false;
    if ((!cur.name || cur.name === cur.id) && s.name && s.name !== cur.id) {
      cur.name = s.name;
      changed = true;
    }
    if (!cur.contextWindow && s.contextWindow) {
      cur.contextWindow = s.contextWindow;
      changed = true;
    }
    if (!cur.maxTokens && s.maxTokens) {
      cur.maxTokens = s.maxTokens;
      changed = true;
    }
    if (!cur.reasoning && s.reasoning) {
      cur.reasoning = true;
      changed = true;
    }
    if (!cur.input?.length && s.input?.length) {
      cur.input = s.input;
      changed = true;
    }
    if (changed) updated++;
  }

  return { models: out, added, updated };
}

/** Suggest a valid provider slug from a base URL when the user hasn't entered one yet. */
export function inferProviderIdFromUrl(rawUrl: string): string {
  try {
    const u = new URL(rawUrl.trim());
    const host = u.hostname.toLowerCase();
    const port = u.port;
    if (port === "11434") return "ollama";
    if (port === "1234") return "lm-studio";
    if (host.includes("openrouter.ai")) return "openrouter-custom";
    if (host === "api.openai.com") return "openai-custom";
    if (host === "api.anthropic.com") return "anthropic-custom";
    if (host === "generativelanguage.googleapis.com") return "google-custom";
    if (host === "127.0.0.1" || host === "localhost" || host === "::1") return "local-llm";
    const cleaned = host
      .replace(/^api\./, "")
      .replace(/[^a-z0-9._-]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48);
    return cleaned || "custom-provider";
  } catch {
    return "";
  }
}
