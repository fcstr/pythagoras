/**
 * Portal-internal pi extension providing the Experimental Semantic Context Framework:
 * - Vector-space & AST-graph exploration tools:
 *   `semantic_map`, `semantic_search`, `semantic_navigate`, `semantic_expand`, `semantic_recall`
 * - Semantic Compaction hook (`session_before_compact`):
 *   Archives compacted turns as searchable `memory_turn` nodes linked to every
 *   exact code symbol ID touched, and produces a compact Semantic Working Set
 *   summary so resuming never needs to re-read entire files.
 */

export default function semanticExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";
  const enableTools = process.env.PYTHAGORAS_SEMANTIC_TOOLS === "1";
  const enableCompact = process.env.PYTHAGORAS_SEMANTIC_COMPACT === "1";
  const explicitToolList = (process.env.PYTHAGORAS_SEMANTIC_TOOL_LIST || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const explicitTools = explicitToolList.length ? new Set(explicitToolList) : null;
  const excluded = new Set(
    (process.env.PYTHAGORAS_EXCLUDE_TOOLS || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );

  function toolActive(name, allowViaCompact = false) {
    if (excluded.has(name)) return false;
    if (explicitTools) return explicitTools.has(name);
    return enableTools || (allowViaCompact && enableCompact);
  }

  function serializeFileOps(raw) {
    if (!raw || typeof raw !== "object") return {};
    const out = {};
    for (const key of ["read", "written", "edited", "readFiles", "modifiedFiles"]) {
      const val = raw[key];
      if (!val) continue;
      if (Array.isArray(val)) {
        out[key] = val.filter((x) => typeof x === "string");
      } else if (val instanceof Set || (typeof val[Symbol.iterator] === "function" && typeof val !== "string")) {
        out[key] = Array.from(val).filter((x) => typeof x === "string");
      }
    }
    return out;
  }

  if (!portalUrl || !token || !sessionId) return;

  async function callSemantic(payload) {
    const res = await fetch(`${portalUrl}/api/internal/semantic`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Pythagoras-Internal": token,
      },
      body: JSON.stringify({ sessionId, ...payload }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function formatHit(h) {
    const ln = Array.isArray(h.lines) ? `L${h.lines[0]}-${h.lines[1]}` : "";
    const edges =
      typeof h.inEdges === "number" || typeof h.outEdges === "number"
        ? ` [in:${h.inEdges || 0} out:${h.outEdges || 0}]`
        : "";
    const extra = h.relation
      ? ` (${h.relation})`
      : typeof h.simFrom === "number"
        ? ` [from:${h.simFrom} to:${h.simTo}]`
        : "";
    return `- ${h.id} (${h.kind}) ${h.name} — ${h.filePath}:${ln} score=${h.score}${edges}${extra}\n  ${h.signature || ""}`;
  }

  // -------------------------------------------------------------------------
  // Semantic Compaction Hook (`session_before_compact`)
  // -------------------------------------------------------------------------
  if (enableCompact) {
    pi.on("session_before_compact", async (event) => {
      try {
        const prep = event?.preparation;
        if (!prep) return undefined;
        const msgs = [
          ...(Array.isArray(prep.messagesToSummarize) ? prep.messagesToSummarize : []),
          ...(Array.isArray(prep.turnPrefixMessages) ? prep.turnPrefixMessages : []),
        ];
        if (!msgs.length) return undefined;
        const data = await callSemantic({
          action: "compact",
          messages: msgs,
          previousSummary: prep.previousSummary || "",
          fileOps: serializeFileOps(prep.fileOps),
          tokensBefore: prep.tokensBefore || 0,
          customInstructions: event.customInstructions || "",
        });
        if (!data || !data.summary) return undefined;
        return {
          compaction: {
            summary: data.summary,
            firstKeptEntryId: prep.firstKeptEntryId,
            tokensBefore: prep.tokensBefore,
            details: {
              semanticCompactionId: data.compactionId,
              seq: data.seq,
              workingSet: data.workingSet || [],
              turnNodeIds: data.turnNodeIds || [],
            },
          },
        };
      } catch {
        // Never block compaction if semantic indexing fails — fall back to pi's default.
        return undefined;
      }
    });
  }

  // -------------------------------------------------------------------------
  // Vector-Space & Structural-Graph Exploration Tools
  // -------------------------------------------------------------------------
  if (toolActive("semantic_map")) {
    pi.registerTool({
      name: "semantic_map",
      label: "Semantic map",
      description:
        "Inspect the conceptual topology of the workspace (and archived conversation memory) via vector clustering. Returns conceptual regions with representative Node IDs — use this first to discover unknown-unknowns without guessing keywords.",
      promptSnippet: "Clustered semantic map of workspace symbols and archived memory",
      parameters: {
        type: "object",
        properties: {
          clusters: { type: "integer", description: "Target number of clusters (default 8, max 16)." },
          includeMemory: { type: "boolean", description: "Include archived conversation memory anchors (default true)." },
        },
      },
      async execute(_id, params) {
        try {
          const data = await callSemantic({
            action: "map",
            clusters: params?.clusters || 8,
            includeMemory: params?.includeMemory !== false,
          });
          const lines = [];
          const st = data.stats || {};
          lines.push(
            `Semantic Map (${st.nodes || 0} nodes, ${st.edges || 0} edges across ${st.files || 0} files; embedder: ${st.embedProvider || "local"})`,
          );
          for (const c of data.clusters || []) {
            lines.push(`\n[${c.cluster}] ${c.label} (${c.nodeCount} nodes, dir: ${c.primaryDir}, cohesion: ${c.cohesion})`);
            for (const r of c.representatives || []) {
              lines.push(`  - ${r.id} (${r.kind}) ${r.name} — ${r.filePath}:L${r.lines[0]}-${r.lines[1]}`);
            }
          }
          if (data.memoryAnchors && data.memoryAnchors.length) {
            lines.push("\n[Archived Conversation Memory]");
            for (const m of data.memoryAnchors) {
              lines.push(`  - ${m.id}: ${m.name} — ${m.signature}`);
            }
          }
          return { content: [{ type: "text", text: lines.join("\n") }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `semantic_map error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (toolActive("semantic_search")) {
    pi.registerTool({
      name: "semantic_search",
      label: "Semantic search",
      description:
        "Hybrid vector + identifier search across AST code symbols, Markdown sections, and archived conversation memory. Returns compact Node IDs, signatures, and graph edge counts — follow up with semantic_navigate or semantic_expand.",
      promptSnippet: "Hybrid vector + symbol search returning Node IDs and signatures",
      parameters: {
        type: "object",
        properties: {
          query: { type: "string", description: "Natural-language concept or identifier query." },
          kind: {
            type: "string",
            enum: ["module", "class", "function", "method", "interface", "section", "memory_turn"],
            description: "Optional filter by node kind.",
          },
          limit: { type: "integer", description: "Max hits (default 10)." },
          includeMemory: { type: "boolean", description: "Include compacted conversation turns (default true)." },
        },
        required: ["query"],
      },
      async execute(_id, params) {
        try {
          const data = await callSemantic({
            action: "search",
            query: params?.query || "",
            kind: params?.kind,
            limit: params?.limit || 10,
            includeMemory: params?.includeMemory !== false,
          });
          const hits = data.hits || [];
          const text = hits.length
            ? `Search "${data.query}" (${hits.length}/${data.totalIndexed} nodes, ${data.embedProvider}):\n` +
              hits.map(formatHit).join("\n")
            : `No semantic matches for "${data.query}".`;
          return { content: [{ type: "text", text }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `semantic_search error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (toolActive("semantic_navigate")) {
    pi.registerTool({
      name: "semantic_navigate",
      label: "Semantic navigate",
      description:
        "Navigate vector space and structural code/memory graph purely by Node ID (no keywords needed). Modes: 'near' (embedding neighbors), 'bridge' (concepts geometrically between nodeId and targetId), 'steer' (Rocchio arithmetic: toward=[ids], away=[ids]), or 'graph' (exact AST calls/imports/contains/touched_in_turn edges).",
      promptSnippet: "Navigate by Node ID: near, bridge, steer (toward/away), or AST graph edges",
      parameters: {
        type: "object",
        properties: {
          mode: {
            type: "string",
            enum: ["near", "bridge", "steer", "graph"],
            description: "Navigation operator.",
          },
          nodeId: { type: "string", description: "Anchor Node ID (required for near, bridge, graph)." },
          targetId: { type: "string", description: "Second anchor Node ID (required for bridge)." },
          toward: {
            type: "array",
            items: { type: "string" },
            description: "Positive example Node IDs (required for steer).",
          },
          away: {
            type: "array",
            items: { type: "string" },
            description: "Negative example Node IDs to push away from (optional for steer).",
          },
          relation: {
            type: "string",
            enum: ["contains", "imports", "calls", "references", "touched_in_turn"],
            description: "Optional edge filter for mode='graph'.",
          },
          beta: { type: "number", description: "Repulsion strength for away IDs in steer (default 0.65)." },
          limit: { type: "integer", description: "Max results (default 10)." },
        },
        required: ["mode"],
      },
      async execute(_id, params) {
        try {
          const data = await callSemantic({ action: "navigate", ...params });
          const lines = [];
          if (data.mode === "graph") {
            lines.push(`Graph around ${data.anchor.id} (${data.anchor.name} @ ${data.anchor.filePath})`);
            lines.push("Outgoing:");
            lines.push(...((data.outgoing || []).length ? data.outgoing.map(formatHit) : ["  (none)"]));
            lines.push("Incoming:");
            lines.push(...((data.incoming || []).length ? data.incoming.map(formatHit) : ["  (none)"]));
          } else {
            lines.push(`Navigate [${data.mode}]:`);
            const hits = data.hits || [];
            lines.push(...(hits.length ? hits.map(formatHit) : ["  (no results)"]));
          }
          return { content: [{ type: "text", text: lines.join("\n") }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `semantic_navigate error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (toolActive("semantic_expand")) {
    pi.registerTool({
      name: "semantic_expand",
      label: "Semantic expand",
      description:
        "Progressive zoom on specific Node IDs: 'signature' (headers only), 'skeleton' (docstrings + method outlines), or 'full' (exact verbatim source with L<n>: line numbers for precise edits; supports startLine pagination for large nodes).",
      promptSnippet: "Progressive zoom (signature / skeleton / full) on exact Node IDs",
      parameters: {
        type: "object",
        properties: {
          nodeIds: {
            type: "array",
            items: { type: "string" },
            description: "One or more Node IDs to expand (max 12).",
          },
          level: {
            type: "string",
            enum: ["signature", "skeleton", "full"],
            description: "Zoom level (default 'full').",
          },
          startLine: {
            type: "integer",
            description: "Optional 1-based file line offset to resume pagination inside a large node at level='full'.",
          },
          maxLines: { type: "integer", description: "Max lines per node at level='full' (default 160, max 600)." },
        },
        required: ["nodeIds"],
      },
      async execute(_id, params) {
        try {
          const data = await callSemantic({
            action: "expand",
            nodeIds: params?.nodeIds || [],
            level: params?.level || "full",
            startLine: params?.startLine,
            maxLines: params?.maxLines || 160,
          });
          const blocks = (data.nodes || []).map((n) => {
            const range = Array.isArray(n.shownRange) ? n.shownRange : n.lines;
            const more = n.hasMore && n.nextStartLine ? `, nextStartLine=${n.nextStartLine}` : "";
            return `=== ${n.id} (${n.kind}) ${n.name} — ${n.filePath}:L${range[0]}-${range[1]} [${n.level}, ~${n.tokensEst} tok${more}] ===\n${n.text}`;
          });
          if (data.missing && data.missing.length) {
            blocks.push(`Missing node IDs: ${data.missing.join(", ")}`);
          }
          return { content: [{ type: "text", text: blocks.join("\n\n") || "(nothing expanded)" }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `semantic_expand error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (toolActive("semantic_recall", true)) {
    pi.registerTool({
      name: "semantic_recall",
      label: "Semantic recall",
      description:
        "Recall archived turns from previous semantic compactions in this conversation, ranked by semantic relevance (or most recent), along with the exact code symbol Node IDs each turn touched.",
      promptSnippet: "Recall compacted conversation turns and their linked symbol anchors",
      parameters: {
        type: "object",
        properties: {
          query: { type: "string", description: "Optional semantic query over compacted turns (blank = most recent)." },
          limit: { type: "integer", description: "Max turns to return (default 8)." },
        },
      },
      async execute(_id, params) {
        try {
          const data = await callSemantic({
            action: "recall",
            query: params?.query || "",
            limit: params?.limit || 8,
          });
          const turns = data.turns || [];
          if (!turns.length) {
            return {
              content: [{ type: "text", text: "No semantically compacted turns archived in this session yet." }],
              details: data,
            };
          }
          const lines = turns.map((t) => {
            const syms = (t.linkedSymbols || [])
              .map((s) => `${s.id}(${s.name})`)
              .join(", ");
            return `- ${t.id} [C${t.compactionSeq} score=${t.score}] ${t.name}\n  ${t.signature}` +
              (syms ? `\n  linked symbols: ${syms}` : "");
          });
          return { content: [{ type: "text", text: lines.join("\n") }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `semantic_recall error: ${e.message}` }], isError: true };
        }
      },
    });
  }
}
