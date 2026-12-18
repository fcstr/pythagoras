import assert from "node:assert/strict";
import test from "node:test";
import {
  authBadgeMeta,
  defaultAuthHeaderForApi,
  filterCatalogueModels,
  inferProviderIdFromUrl,
  MAX_FILTERED_MODELS,
  mergeScannedModels,
  parseCustomModelsText,
  serializeCustomModels,
} from "../web/src/models-config.ts";

test("parseCustomModelsText & serializeCustomModels round-trip model definitions", () => {
  const input = [
    "qwen3:32b | Qwen 3 32B | 131072 | 16384 | reasoning",
    "gemini-proxy-flash | Gemini Flash Proxy | 1048576",
    "plain-model",
    "",
  ].join("\n");

  const parsed = parseCustomModelsText(input);
  assert.deepEqual(parsed, [
    { id: "qwen3:32b", name: "Qwen 3 32B", contextWindow: 131072, maxTokens: 16384, reasoning: true },
    { id: "gemini-proxy-flash", name: "Gemini Flash Proxy", contextWindow: 1048576, reasoning: false },
    { id: "plain-model", name: "plain-model", reasoning: false },
  ]);

  const serialized = serializeCustomModels(parsed);
  assert.deepEqual(parseCustomModelsText(serialized), parsed);
});

test("filterCatalogueModels matches across provider/id/name and reports totalMatches", () => {
  const models = [
    ...Array.from({ length: 260 }, (_, i) => ({
      provider: "openrouter",
      id: `vendor/model-${i}`,
      name: `Vendor Model ${i}`,
    })),
    { provider: "google-ai-ultra", id: "gemini-4-hydrogen", name: "Gemini 4 Hydrogen" },
    { provider: "google", id: "gemini-3.5-flash", name: "Gemini 3.5 Flash" },
  ];

  // With the expanded limit (500), Gemini models after 260 entries remain visible.
  const all = filterCatalogueModels(models, "");
  assert.equal(all.totalMatches, 262);
  assert.equal(all.visible.length, 262);
  assert.ok(MAX_FILTERED_MODELS >= 500);

  // Explicit small limit reports totalMatches > visible.length so UI can notify truncation.
  const capped = filterCatalogueModels(models, "", 200);
  assert.equal(capped.visible.length, 200);
  assert.equal(capped.totalMatches, 262);

  // Filtering searches full catalog before capping.
  const gems = filterCatalogueModels(models, "gemini", 200);
  assert.equal(gems.totalMatches, 2);
  assert.deepEqual(
    gems.visible.map((m) => `${m.provider}/${m.id}`),
    ["google-ai-ultra/gemini-4-hydrogen", "google/gemini-3.5-flash"]
  );
});

test("authBadgeMeta distinguishes active OAuth, expired OAuth, keys, and unconfigured", () => {
  assert.equal(authBadgeMeta({ authStatus: "oauth", oauthExpired: false }).label, "OAuth");
  assert.equal(authBadgeMeta({ authStatus: "oauth", oauthExpired: true }).label, "OAuth expired");
  assert.equal(authBadgeMeta({ authStatus: "api_key", oauthExpired: false }).label, "API key");
  assert.equal(authBadgeMeta({ authStatus: "env", oauthExpired: false }).label, "Env key");
  assert.equal(authBadgeMeta({ authStatus: "no_auth", oauthExpired: false }).label, "Local / no auth");
  assert.equal(authBadgeMeta({ authStatus: "extension", oauthExpired: false }).label, "Extension");
  assert.equal(authBadgeMeta({ authStatus: "none", oauthExpired: false }).label, "Not configured");
});

test("mergeScannedModels preserves overrides, enriches metadata, and appends new models", () => {
  const existing = [
    { id: "qwen3:32b", name: "My Custom Qwen", contextWindow: 65536, reasoning: false },
  ];
  const scanned = [
    { id: "qwen3:32b", name: "Qwen 3 32B", contextWindow: 131072, maxTokens: 16384, reasoning: true },
    { id: "llama3.3:70b", name: "Llama 3.3 70B", contextWindow: 131072, reasoning: false },
  ];
  const merged = mergeScannedModels(existing, scanned);
  assert.equal(merged.added, 1);
  assert.equal(merged.updated, 1);
  assert.deepEqual(merged.models, [
    { id: "qwen3:32b", name: "My Custom Qwen", contextWindow: 65536, maxTokens: 16384, reasoning: true },
    { id: "llama3.3:70b", name: "Llama 3.3 70B", contextWindow: 131072, reasoning: false },
  ]);
});

test("inferProviderIdFromUrl suggests valid provider slugs from endpoint URLs", () => {
  assert.equal(inferProviderIdFromUrl("http://127.0.0.1:11434/v1"), "ollama");
  assert.equal(inferProviderIdFromUrl("http://127.0.0.1:1234/v1"), "lm-studio");
  assert.equal(inferProviderIdFromUrl("http://127.0.0.1:8080/v1"), "local-llm");
  assert.equal(inferProviderIdFromUrl("https://openrouter.ai/api/v1"), "openrouter-custom");
  assert.equal(inferProviderIdFromUrl("https://vllm.internal.lan/v1"), "vllm.internal.lan");
});

test("defaultAuthHeaderForApi disables Bearer header by default for native key protocols", () => {
  assert.equal(defaultAuthHeaderForApi("openai-completions"), true);
  assert.equal(defaultAuthHeaderForApi("openai-responses"), true);
  assert.equal(defaultAuthHeaderForApi("google-generative-ai"), false);
  assert.equal(defaultAuthHeaderForApi("anthropic-messages"), false);
});
