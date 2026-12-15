/**
 * Portal-internal pi extension providing swarm orchestration tools (`subagent`
 * and `subagents`) for top-level sessions.
 *
 * Each subagent runs in a persisted child chat under this session so users can
 * inspect transcripts, watch progress in the Subagents side panel, steer
 * workers mid-run, or continue finished workers by ID.
 */

export default function subagentExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const parentId = process.env.PYTHAGORAS_SESSION_ID || "";
  const defaultMode = process.env.PYTHAGORAS_SUBAGENT_MODE || "background";
  const maxParallel = Number(process.env.PYTHAGORAS_SUBAGENT_MAX_PARALLEL || "3") || 3;

  async function callPortal(path, payload) {
    if (!portalUrl || !token || !parentId) {
      throw new Error("Portal subagent callback environment is not configured.");
    }
    const res = await fetch(`${portalUrl}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Pythagoras-Internal": token,
      },
      body: JSON.stringify({ parentId, ...payload }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  const concurrencyNote =
    maxParallel === 1
      ? "One subagent runs at a time; additional calls queue until it finishes."
      : `Up to ${maxParallel} subagents run in parallel; additional calls queue for a free slot.`;

  const modeNote =
    defaultMode === "background"
      ? "By default calls run in the background (returning immediately; results arrive later as <subagent-result> messages). Pass background=false to wait synchronously for the answer."
      : "By default calls wait for the subagent's final answer. Pass background=true to fan out parallel workers in the background.";

  pi.registerTool({
    name: "subagent",
    label: "Subagent",
    description:
      `Delegate a self-contained task to a subagent (or fan out a parallel swarm of workers) running in its own child chat with its own context. ` +
      `Optionally pass agentId to delegate to a specific specialist agent (discoverable via subagents action="agents"), ` +
      `pass model as "provider/modelId" to run on a specific model (discoverable via subagents action="models"), ` +
      `or pass id to steer a running subagent or continue a finished one with its prior history. ` +
      `${modeNote} ${concurrencyNote}`,
    promptSnippet: "Delegate, steer, or continue a subagent / parallel swarm worker child chat",
    parameters: {
      type: "object",
      properties: {
        task: {
          type: "string",
          description: "Self-contained instructions for the subagent, or a follow-up/steering message when `id` is provided.",
        },
        title: {
          type: "string",
          description: "Short display label for the subagent child chat (optional).",
        },
        id: {
          type: "string",
          description: "Existing subagent child chat ID to steer while running or continue after finishing (optional).",
        },
        agentId: {
          type: "string",
          description: "Optional named agent ID to run this subagent as (e.g. 'architect', 'reviewer'). Defaults to current chat's agent.",
        },
        mode: {
          type: "string",
          description: "Optional chat mode ID (e.g. 'standard', 'code', 'plan', or a custom mode). Defaults to the parent chat's mode.",
        },
        model: {
          type: "string",
          description: 'Optional model override as "provider/modelId" (discoverable via subagents action="models"; omit or "auto" to inherit parent model).',
        },
        background: {
          type: "boolean",
          description: "Run asynchronously in the background (true) or block until the subagent finishes (false).",
        },
      },
      required: ["task"],
    },
    async execute(_toolCallId, params) {
      try {
        const data = await callPortal("/api/internal/subagents/run", {
          task: params?.task,
          title: params?.title,
          id: params?.id,
          agentId: params?.agentId,
          mode: params?.mode,
          model: params?.model,
          background: params?.background,
        });
        const text =
          data.steered || data.background
            ? data.message || `Subagent ${data.id} (${data.status}).`
            : [
                `Subagent ${data.id} ("${data.title}") finished (${data.status}).`,
                "",
                data.answer || data.message || "(No output)",
              ].join("\n");
        return {
          content: [{ type: "text", text }],
          details: data,
        };
      } catch (err) {
        return {
          content: [{ type: "text", text: `Subagent error: ${err?.message || String(err)}` }],
          isError: true,
        };
      }
    },
  });

  pi.registerTool({
    name: "subagents",
    label: "Manage subagents",
    description:
      'Inspect or manage subagents / swarm workers for this chat. Actions: "list" (show child subagents, statuses, and pool slots), ' +
      '"stop" (cancel/abort a queued or running subagent by id), "agents" (list available specialist agents you can delegate to), ' +
      'or "models" (list available provider/modelId options you can pass to subagent model=...).',
    promptSnippet: "List subagents, stop a subagent, list specialist agents, or list available models",
    parameters: {
      type: "object",
      properties: {
        action: {
          type: "string",
          enum: ["list", "stop", "agents", "models"],
          description: 'Operation to perform: "list", "stop", "agents", or "models".',
        },
        id: {
          type: "string",
          description: 'Subagent child chat ID (required when action is "stop").',
        },
      },
      required: ["action"],
    },
    async execute(_toolCallId, params) {
      try {
        const action = params?.action;
        const data = await callPortal("/api/internal/subagents/manage", {
          action,
          id: params?.id,
        });
        let text = "";
        if (action === "agents") {
          const list = data.agents || [];
          text = list.length
            ? list.map((a) => `- ${a.id}: ${a.name}${a.first ? " (default)" : ""}`).join("\n")
            : "No agents found.";
        } else if (action === "models") {
          const list = data.models || [];
          text = list.length
            ? list
                .map(
                  (m) =>
                    `- ${m.spec}` +
                    (m.name && m.name !== m.id ? ` (${m.name})` : "") +
                    (m.contextWindow ? ` [ctx: ${m.contextWindow}]` : ""),
                )
                .join("\n")
            : "No models reported.";
        } else if (action === "stop") {
          text = `Stopped subagent ${data.id} ("${data.title || data.id}").`;
        } else {
          const items = data.subagents || [];
          const pool = data.pool || {};
          const header = `Pool: ${pool.running ?? 0}/${pool.maxParallel ?? maxParallel} running, ${pool.queued ?? 0} queued.`;
          if (!items.length) {
            text = `${header}\nNo subagents have been started in this chat.`;
          } else {
            const lines = items.map(
              (s) =>
                `- ${s.id} [${s.status}] "${s.title}" (agent: ${s.agentId})` +
                (s.error ? ` — error: ${s.error}` : ""),
            );
            text = `${header}\n${lines.join("\n")}`;
          }
        }
        return {
          content: [{ type: "text", text }],
          details: data,
        };
      } catch (err) {
        return {
          content: [{ type: "text", text: `Subagents error: ${err?.message || String(err)}` }],
          isError: true,
        };
      }
    },
  });
}
