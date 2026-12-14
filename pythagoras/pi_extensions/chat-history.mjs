/**
 * Portal-internal pi extension providing the `chat_history` tool.
 *
 * Allows an agent to list, read, and search its own past chats (and sibling
 * chats in the same workspace) for continuity across sessions.
 */

export default function chatHistoryExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";

  pi.registerTool({
    name: "chat_history",
    label: "Chat history",
    description:
      'Inspect past conversations belonging to this agent or workspace. Actions: ' +
      '"list" (recent past chats), "read" (read messages from a specific chat id), ' +
      'or "search" (search past chats by keyword).',
    promptSnippet: "List, read, or search this agent's past chats",
    parameters: {
      type: "object",
      properties: {
        action: {
          type: "string",
          enum: ["list", "read", "search"],
          description: 'Operation: "list", "read", or "search".',
        },
        chatId: {
          type: "string",
          description: 'Target chat ID (required when action is "read").',
        },
        query: {
          type: "string",
          description: 'Search text (required when action is "search").',
        },
        limit: {
          type: "integer",
          description: "Maximum items/messages to return (optional).",
        },
        offset: {
          type: "integer",
          description: 'Message offset for pagination when action is "read" (optional).',
        },
      },
      required: ["action"],
    },
    async execute(_toolCallId, params) {
      if (!portalUrl || !token || !sessionId) {
        return {
          content: [{ type: "text", text: "Error: portal internal callback URL is not configured." }],
          isError: true,
        };
      }
      const res = await fetch(`${portalUrl}/api/internal/history`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Pythagoras-Internal": token,
        },
        body: JSON.stringify({
          sessionId,
          action: params?.action,
          chatId: params?.chatId,
          query: params?.query,
          limit: params?.limit,
          offset: params?.offset,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return {
          content: [{ type: "text", text: `chat_history error: ${data.error || res.status}` }],
          isError: true,
        };
      }
      const action = params?.action;
      let text = "";
      if (action === "list") {
        const chats = data.chats || [];
        text = chats.length
          ? chats.map((c) => `- ${c.id} "${c.title}" [${c.status}] (${c.updatedAt}) ${c.workspace}`).join("\n")
          : "No past chats found.";
      } else if (action === "read") {
        const msgs = data.messages || [];
        const header = `Chat "${data.title}" (${data.id}) — showing ${msgs.length} of ${data.totalMessages} messages (offset ${data.offset}):`;
        const body = msgs.map((m) => `[${m.role}] ${m.text}`).join("\n\n");
        text = `${header}\n\n${body || "(empty)"}`;
      } else {
        const hits = data.hits || [];
        text = hits.length
          ? hits
              .map(
                (h) =>
                  `- ${h.id} "${h.title}" (${h.matches} match${h.matches === 1 ? "" : "es"})\n` +
                  (h.snippets || []).map((s) => `    [${s.role}] ${s.excerpt}`).join("\n"),
              )
              .join("\n")
          : `No past chats matched "${params?.query || ""}".`;
      }
      return {
        content: [{ type: "text", text }],
        details: data,
      };
    },
  });
}
