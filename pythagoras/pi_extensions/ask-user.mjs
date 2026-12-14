/**
 * Portal-internal pi extension providing the `ask_user` tool.
 *
 * Lets an agent pause cleanly and present a structured question card (options,
 * multi-select, or custom input) directly in the browser chat UI.
 */

export default function askUserExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";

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
    async execute(_toolCallId, params) {
      if (!portalUrl || !token || !sessionId) {
        return {
          content: [{ type: "text", text: "Error: portal internal callback URL is not configured." }],
          isError: true,
        };
      }
      const res = await fetch(`${portalUrl}/api/internal/questions/ask`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Pythagoras-Internal": token,
        },
        body: JSON.stringify({
          sessionId,
          question: params?.question,
          options: params?.options,
          allowCustom: params?.allowCustom,
          multiple: params?.multiple,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return {
          content: [{ type: "text", text: `ask_user error: ${data.error || res.status}` }],
          isError: true,
        };
      }
      if (data.cancelled) {
        return {
          content: [{ type: "text", text: `User did not answer (${data.reason || "dismissed"}).` }],
          details: data,
        };
      }
      return {
        content: [{ type: "text", text: `User answered: ${data.answer || "(empty)"}` }],
        details: data,
      };
    },
  });
}
