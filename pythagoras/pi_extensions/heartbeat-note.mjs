/**
 * Portal-internal pi extension loaded for heartbeat sessions.
 *
 * Exposes the `note_activity` tool so an agent performing a read-only
 * heartbeat check can post concise notes to its Activity feed without
 * modifying workspace files or messaging channels directly.
 */

export default function heartbeatNoteExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const agentId = process.env.PYTHAGORAS_AGENT_ID || "home";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";

  pi.registerTool({
    name: "note_activity",
    label: "Note activity",
    description:
      "Record a concise note in this agent's Activity feed when a heartbeat check finds something worth the user's attention.",
    promptSnippet: "Post an Activity note for something found during a heartbeat check",
    parameters: {
      type: "object",
      properties: {
        title: {
          type: "string",
          description: "Short headline (up to 200 characters) summarizing what needs attention.",
        },
        detail: {
          type: "string",
          description: "Concise details, file paths, or context (up to 4000 characters).",
        },
      },
      required: ["title"],
    },
    async execute(_toolCallId, params) {
      const title = typeof params?.title === "string" ? params.title.trim() : "";
      const detail = typeof params?.detail === "string" ? params.detail.trim() : "";
      if (!title) {
        return {
          content: [{ type: "text", text: "Error: title is required." }],
          isError: true,
        };
      }
      if (!portalUrl || !token) {
        return {
          content: [{ type: "text", text: "Error: portal internal callback URL is not configured." }],
          isError: true,
        };
      }
      const res = await fetch(`${portalUrl}/api/internal/activity`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Pythagoras-Internal": token,
        },
        body: JSON.stringify({ agentId, sessionId: sessionId || null, title, detail }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return {
          content: [{ type: "text", text: `Failed to record note: ${data.error || res.status}` }],
          isError: true,
        };
      }
      return {
        content: [{ type: "text", text: `Recorded Activity note "${title}".` }],
        details: data,
      };
    },
  });
}
