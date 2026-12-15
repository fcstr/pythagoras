/**
 * Portal-internal pi extension for the Prompt-Injection Guard.
 *
 * Delegates every `tool_call` and `tool_result` to the Pythagoras portal over
 * loopback HTTP so rules, allowlists, routine exemptions, MCP trust settings,
 * grants, and per-session taint state apply immediately without restarting pi.
 */

const RETRY_DELAY_MS = 300;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export default function guardExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";

  if (!portalUrl || !token || !sessionId) {
    return;
  }

  async function postJson(path, body, signal) {
    let lastErr = null;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const res = await fetch(`${portalUrl}${path}`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Pythagoras-Internal": token,
          },
          body: JSON.stringify(body),
          ...(signal ? { signal } : {}),
        });
        const data = await res.json().catch(() => ({}));
        return { res, data };
      } catch (err) {
        lastErr = err;
        if (signal?.aborted || err?.name === "AbortError") throw err;
        if (attempt === 0) await sleep(RETRY_DELAY_MS);
      }
    }
    throw lastErr;
  }

  pi.on("tool_call", async (event, ctx) => {
    let verdict;
    try {
      const { res, data } = await postJson(
        "/api/internal/guard/tool-call",
        {
          sessionId,
          toolName: String(event.toolName ?? ""),
          input: event.input ?? {},
          parentToolCallId:
            typeof event.parentToolCallId === "string" && event.parentToolCallId
              ? event.parentToolCallId
              : null,
        },
        ctx?.signal,
      );
      if (!res.ok) return undefined;
      verdict = data;
    } catch (err) {
      if (ctx?.signal?.aborted || err?.name === "AbortError") {
        return { block: true, reason: "Aborted while checking guard policy." };
      }
      // Portal temporarily unreachable (e.g. shutting down) — do not crash pi.
      return undefined;
    }

    if (!verdict || verdict.action === "allow") {
      return undefined;
    }

    if (verdict.action === "block") {
      return {
        block: true,
        reason: String(verdict.reason || "Blocked by the Pythagoras guard."),
      };
    }

    if (verdict.action === "confirm") {
      let approved = false;
      try {
        if (ctx?.ui?.confirm) {
          const answer = await ctx.ui.confirm(
            String(verdict.title || `Allow ${event.toolName}?`),
            String(verdict.message || ""),
          );
          approved = answer === true;
        }
      } catch {
        approved = false;
      }

      try {
        await postJson("/api/internal/guard/confirm-result", {
          sessionId,
          toolName: String(event.toolName ?? ""),
          subject: String(verdict.subject || ""),
          ruleName: String(verdict.ruleName || ""),
          ruleWhy: String(verdict.ruleWhy || ""),
          approved,
        });
      } catch {
        // Best-effort audit logging.
      }

      if (approved) {
        return undefined;
      }
      return {
        block: true,
        reason: String(verdict.refuseReason || "Refused by user."),
      };
    }

    return undefined;
  });

  pi.on("tool_result", async (event) => {
    try {
      const { res, data } = await postJson("/api/internal/guard/tool-result", {
        sessionId,
        toolName: String(event.toolName ?? ""),
        input: event.input ?? {},
        content: Array.isArray(event.content) ? event.content : [],
        isError: Boolean(event.isError),
        parentToolCallId:
          typeof event.parentToolCallId === "string" && event.parentToolCallId
            ? event.parentToolCallId
            : null,
      });
      if (res.ok && data?.modified && Array.isArray(data.content)) {
        return { content: data.content };
      }
    } catch {
      // Best-effort wrapping if portal is unreachable.
    }
    return undefined;
  });
}
