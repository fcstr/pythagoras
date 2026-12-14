/**
 * Portal-internal pi extension providing the 8 shared Kanban board tools.
 *
 * Agents (top-level chats, orchestrators, subagents, and routines) can read
 * boards, create boards/columns/cards, update fields & progress notes, move
 * cards across columns, and archive completed cards. Permanent deletion of
 * boards, columns, or cards is reserved for humans in the UI.
 */

const TOOL_SPECS = [
  {
    name: "kanban_boards",
    label: "Kanban boards",
    description: "List all kanban boards with column card counts and workspace tags.",
    promptSnippet: "List kanban boards and card counts",
    parameters: {
      type: "object",
      properties: {},
    },
  },
  {
    name: "kanban_board",
    label: "Kanban board",
    description:
      "Read a kanban board: its columns and cards top-first with ids, priority, labels, assignee, due date, description, and latest note. Filter by column, label, assignee, or priority. Archived cards are omitted unless archived is true.",
    promptSnippet: "Read a kanban board's columns and cards",
    parameters: {
      type: "object",
      properties: {
        board: { type: "string", description: "The board's id (b-...) or exact name." },
        column: { type: "string", description: "Only show this column, by id or name." },
        label: { type: "string", description: "Only show cards with this label." },
        assignee: { type: "string", description: "Only show cards assigned to this person or agent." },
        priority: { type: "string", enum: ["low", "medium", "high", "urgent"], description: "Only show cards with this priority." },
        archived: { type: "boolean", description: "Include archived cards." },
      },
      required: ["board"],
    },
  },
  {
    name: "kanban_create_board",
    label: "Kanban create board",
    description:
      "Create a new kanban board. Columns default to To do, In progress, and Done unless provided. Board names must be unique.",
    promptSnippet: "Create a kanban board",
    parameters: {
      type: "object",
      properties: {
        name: { type: "string", description: "The board's name." },
        description: { type: "string", description: "What the board is for." },
        columns: {
          type: "array",
          items: { type: "string" },
          description: "Column names left to right.",
        },
        workspace: {
          type: "string",
          description: "Optional project workspace path to associate with this board.",
        },
      },
      required: ["name"],
    },
  },
  {
    name: "kanban_add_column",
    label: "Kanban add column",
    description: "Add a column to a kanban board at the right end or at a 1-based position.",
    promptSnippet: "Add a column to a kanban board",
    parameters: {
      type: "object",
      properties: {
        board: { type: "string", description: "The board's id (b-...) or exact name." },
        name: { type: "string", description: "The new column's name." },
        position: { type: "integer", description: "1-based position (1 is leftmost)." },
      },
      required: ["board", "name"],
    },
  },
  {
    name: "kanban_add_card",
    label: "Kanban add card",
    description:
      "Add a card to a kanban board (bottom of the first column unless column and/or 1-based position are specified).",
    promptSnippet: "Add a card to a kanban board",
    parameters: {
      type: "object",
      properties: {
        board: { type: "string", description: "The board's id (b-...) or exact name." },
        title: { type: "string", description: "Short one-line title for the card." },
        column: { type: "string", description: "Target column id or name." },
        position: { type: "integer", description: "1-based position in the column (1 is top)." },
        description: { type: "string", description: "Detailed context or acceptance criteria (Markdown supported)." },
        labels: { type: "array", items: { type: "string" }, description: "Short tags/labels." },
        assignee: { type: "string", description: "Person or agent responsible." },
        priority: { type: "string", enum: ["low", "medium", "high", "urgent"], description: "Priority level." },
        due: { type: "string", description: "Due date as YYYY-MM-DD." },
        linkSession: { type: "boolean", description: "Link this chat session to the card." },
      },
      required: ["board", "title"],
    },
  },
  {
    name: "kanban_update_card",
    label: "Kanban update card",
    description:
      "Update a kanban card by id (c-...): provide only fields that change. Pass note to record a progress update in its activity trail. Pass archived=false to restore an archived card.",
    promptSnippet: "Update fields or add a progress note on a kanban card",
    parameters: {
      type: "object",
      properties: {
        card: { type: "string", description: "The card's id (c-...)." },
        title: { type: "string", description: "New title." },
        description: { type: "string", description: "New description." },
        labels: { type: "array", items: { type: "string" }, description: "Replacement list of labels." },
        assignee: { type: "string", description: "Assignee (empty string clears it)." },
        priority: { type: "string", enum: ["", "low", "medium", "high", "urgent"], description: "Priority (empty string clears it)." },
        due: { type: "string", description: "Due date YYYY-MM-DD (empty string clears it)." },
        archived: { type: "boolean", description: "false restores from archive; true archives." },
        linkSession: { type: "boolean", description: "true links this chat; false clears the linked chat." },
        note: { type: "string", description: "Progress note appended to the card's activity." },
      },
      required: ["card"],
    },
  },
  {
    name: "kanban_move_card",
    label: "Kanban move card",
    description:
      "Move a kanban card to another column (or reorder within its column) at optional 1-based position, with an optional progress note.",
    promptSnippet: "Move a kanban card to a column",
    parameters: {
      type: "object",
      properties: {
        card: { type: "string", description: "The card's id (c-...)." },
        column: { type: "string", description: "Destination column id or name." },
        position: { type: "integer", description: "1-based position in destination column (1 is top)." },
        note: { type: "string", description: "Optional note explaining the transition." },
      },
      required: ["card", "column"],
    },
  },
  {
    name: "kanban_archive_card",
    label: "Kanban archive card",
    description:
      "Archive a completed or obsolete card so it leaves the active board (humans can still restore it; agents cannot delete cards).",
    promptSnippet: "Archive a kanban card",
    parameters: {
      type: "object",
      properties: {
        card: { type: "string", description: "The card's id (c-...)." },
        note: { type: "string", description: "Optional closing note." },
      },
      required: ["card"],
    },
  },
];

export default function kanbanExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";
  const excluded = new Set(
    (process.env.PYTHAGORAS_EXCLUDE_TOOLS || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );

  for (const spec of TOOL_SPECS) {
    if (excluded.has(spec.name)) continue;
    pi.registerTool({
      ...spec,
      async execute(_toolCallId, params) {
        if (!portalUrl || !token || !sessionId) {
          return {
            content: [{ type: "text", text: "Error: portal internal callback URL is not configured." }],
            isError: true,
          };
        }
        const res = await fetch(`${portalUrl}/api/internal/kanban`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Pythagoras-Internal": token,
          },
          body: JSON.stringify({
            sessionId,
            tool: spec.name,
            params: params || {},
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          return {
            content: [{ type: "text", text: `${spec.name} error: ${data.error || res.status}` }],
            isError: true,
          };
        }
        return {
          content: [{ type: "text", text: data.text || "Done." }],
          details: data.details || {},
        };
      },
    });
  }
}
