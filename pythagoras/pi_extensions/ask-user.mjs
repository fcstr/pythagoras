/**
 * Portal-internal pi extension providing the `ask_user` tool.
 *
 * Lets an agent pause cleanly and present a structured question card (options,
 * multi-select, or custom input) directly in the browser chat UI.
 */

const WAIT_CHUNK_SEC = 20;

export default function askUserExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";

  async function postJson(path, body, signal) {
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
  }

  async function cancelQuietly(questionId, reason) {
    if (!questionId) return;
    try {
      await postJson("/api/internal/questions/cancel", { sessionId, questionId, reason });
    } catch {
      // Best-effort cleanup when the tool call is aborted or the portal restarts.
    }
  }

  pi.registerTool({
    name: "ask_user",
    label: "Ask user",
    description:
      "Ask the user a structured question in the browser chat UI and wait for their answer. " +
      "Use for genuine choices or clarifications before making big changes or dispatching a swarm.",
    promptSnippet: "Ask the user a structured question with optional choices",
    parameters: {
      type: "object",
      properties: {
        question: {
          type: "string",
          description: "The question to display to the user.",
        },
        options: {
          type: "array",
          items: { type: "string" },
          description: "Optional list of concise choices the user can click.",
        },
        allowCustom: {
          type: "boolean",
          description: "Allow the user to type a custom answer alongside options (default true).",
        },
        multiple: {
          type: "boolean",
          description: "Allow selecting multiple options (default false).",
        },
      },
      required: ["question"],
    },
    async execute(_toolCallId, params, signal) {
      if (!portalUrl || !token || !sessionId) {
        return {
          content: [{ type: "text", text: "Error: portal internal callback URL is not configured." }],
          isError: true,
        };
      }
      const payload = {
        sessionId,
        question: params?.question,
        options: params?.options,
        allowCustom: params?.allowCustom,
        multiple: params?.multiple,
      };
      let questionId = "";
      try {
        const started = await postJson("/api/internal/questions/start", payload, signal);
        if (started.res.status === 404) {
          // Backwards-compatible fallback if talking to an older portal without /start + /wait.
          const legacy = await postJson("/api/internal/questions/ask", payload, signal);
          if (!legacy.res.ok) {
            return {
              content: [{ type: "text", text: `ask_user error: ${legacy.data.error || legacy.res.status}` }],
              isError: true,
            };
          }
          if (legacy.data.cancelled) {
            return {
              content: [{ type: "text", text: `User did not answer (${legacy.data.reason || "dismissed"}).` }],
              details: legacy.data,
            };
          }
          return {
            content: [{ type: "text", text: `User answered: ${legacy.data.answer || "(empty)"}` }],
            details: legacy.data,
          };
        }
        if (!started.res.ok) {
          return {
            content: [{ type: "text", text: `ask_user error: ${started.data.error || started.res.status}` }],
            isError: true,
          };
        }
        questionId = String(started.data.id || "");
        if (!questionId) {
          return {
            content: [{ type: "text", text: "ask_user error: portal did not return a question id" }],
            isError: true,
          };
        }

        // Poll in short long-poll chunks (< undici's 300s headersTimeout) so waiting
        // up to the server's 10-minute deadline never trips `fetch failed`.
        while (true) {
          if (signal?.aborted) {
            await cancelQuietly(questionId, "Aborted");
            return {
              content: [{ type: "text", text: "User did not answer (aborted)." }],
              details: { cancelled: true, reason: "Aborted" },
            };
          }
          const polled = await postJson(
            "/api/internal/questions/wait",
            { sessionId, questionId, waitSec: WAIT_CHUNK_SEC },
            signal,
          );
          if (polled.res.status === 404) {
            questionId = "";
            return {
              content: [{ type: "text", text: "User did not answer (question expired)." }],
              details: { cancelled: true, reason: "Question expired" },
            };
          }
          if (!polled.res.ok) {
            await cancelQuietly(questionId, "Wait failed");
            questionId = "";
            return {
              content: [{ type: "text", text: `ask_user error: ${polled.data.error || polled.res.status}` }],
              isError: true,
            };
          }
          if (polled.data.pending) {
            continue;
          }
          questionId = "";
          if (polled.data.cancelled) {
            return {
              content: [{ type: "text", text: `User did not answer (${polled.data.reason || "dismissed"}).` }],
              details: polled.data,
            };
          }
          return {
            content: [{ type: "text", text: `User answered: ${polled.data.answer || "(empty)"}` }],
            details: polled.data,
          };
        }
      } catch (err) {
        if (questionId) {
          await cancelQuietly(questionId, signal?.aborted ? "Aborted" : "Client error");
        }
        if (signal?.aborted || err?.name === "AbortError") {
          return {
            content: [{ type: "text", text: "User did not answer (aborted)." }],
            details: { cancelled: true, reason: "Aborted" },
          };
        }
        const msg = err instanceof Error ? err.message : String(err);
        return {
          content: [{ type: "text", text: `ask_user error: ${msg}` }],
          isError: true,
        };
      }
    },
  });
}
