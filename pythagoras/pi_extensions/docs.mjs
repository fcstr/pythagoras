/**
 * Portal-internal pi extension providing workspace document collaboration tools
 * (`doc_list`, `doc_read`, `doc_create`, `doc_edit`, `doc_comment`).
 */

export default function docsExtension(pi) {
  const portalUrl = (process.env.PYTHAGORAS_INTERNAL_URL || "").replace(/\/+$/, "");
  const token = process.env.PYTHAGORAS_INTERNAL_TOKEN || "";
  const sessionId = process.env.PYTHAGORAS_SESSION_ID || "";
  const excluded = new Set(
    (process.env.PYTHAGORAS_EXCLUDE_TOOLS || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );

  if (!portalUrl || !token || !sessionId) return;

  async function callDocs(payload) {
    const res = await fetch(`${portalUrl}/api/internal/docs`, {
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

  if (!excluded.has("doc_list")) {
    pi.registerTool({
      name: "doc_list",
      label: "List documents",
      description: "List Markdown documents stored in this workspace's documents/ folder.",
      promptSnippet: "List Markdown documents in this workspace",
      parameters: {
        type: "object",
        properties: {
          query: { type: "string", description: "Optional search filter." },
        },
      },
      async execute(_id, params) {
        try {
          const data = await callDocs({ action: "list", query: params?.query || "" });
          const docs = data.documents || [];
          const text = docs.length
            ? docs
                .map(
                  (d) =>
                    `- ${d.id}: "${d.title}" (${d.filename}, rev ${d.revision}` +
                    (d.openThreads ? `, ${d.openThreads} open thread(s)` : "") +
                    ")",
                )
                .join("\n")
            : "No documents in this workspace yet.";
          return { content: [{ type: "text", text }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `doc_list error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("doc_read")) {
    pi.registerTool({
      name: "doc_read",
      label: "Read document",
      description: "Read a workspace document by ID, including its current revision and comment threads.",
      promptSnippet: "Read a document by ID with revision and comments",
      parameters: {
        type: "object",
        properties: {
          docId: { type: "string", description: "Document ID (e.g. doc-xxxx)." },
          fromLine: { type: "integer", description: "Optional 1-based starting line." },
        },
        required: ["docId"],
      },
      async execute(_id, params) {
        try {
          const data = await callDocs({
            action: "read",
            docId: params?.docId,
            fromLine: params?.fromLine,
          });
          const threads = (data.threads || [])
            .map(
              (t) =>
                `[${t.id}${t.resolved ? " resolved" : " open"}]` +
                (t.quote ? ` on "${t.quote}"` : "") +
                ": " +
                (t.comments || []).map((c) => `${c.author}: ${c.body}`).join(" | "),
            )
            .join("\n");
          const header = `# ${data.title} (${data.id}, rev ${data.revision}, ${data.filename})`;
          const text = [
            header,
            "",
            data.markdown,
            data.truncated ? `\n…(truncated; pass fromLine to read more of ${data.totalLines} lines)` : "",
            threads ? `\n---\nComment threads:\n${threads}` : "",
          ]
            .filter(Boolean)
            .join("\n");
          return { content: [{ type: "text", text }], details: data };
        } catch (e) {
          return { content: [{ type: "text", text: `doc_read error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("doc_create")) {
    pi.registerTool({
      name: "doc_create",
      label: "Create document",
      description:
        "Create a new Markdown document in this workspace's documents/ folder. Refuses content containing secrets.",
      promptSnippet: "Create a new Markdown document in documents/",
      parameters: {
        type: "object",
        properties: {
          title: { type: "string", description: "Document title." },
          markdown: { type: "string", description: "Initial Markdown body." },
          filename: { type: "string", description: "Optional .md filename." },
        },
        required: ["title"],
      },
      async execute(_id, params) {
        try {
          const data = await callDocs({
            action: "create",
            title: params?.title,
            markdown: params?.markdown,
            filename: params?.filename,
          });
          return {
            content: [
              {
                type: "text",
                text: `Created document ${data.id} ("${data.title}", ${data.filename}, rev ${data.revision}).`,
              },
            ],
            details: data,
          };
        } catch (e) {
          return { content: [{ type: "text", text: `doc_create error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("doc_edit")) {
    pi.registerTool({
      name: "doc_edit",
      label: "Edit document",
      description:
        "Apply exact non-overlapping quoted replacements to a document at a specific baseRevision (all-or-nothing; refuses stale revisions or secrets).",
      promptSnippet: "Apply exact quoted edits to a document at baseRevision",
      parameters: {
        type: "object",
        properties: {
          docId: { type: "string", description: "Document ID (doc-xxxx)." },
          baseRevision: { type: "integer", description: "Revision number you read and are editing from." },
          edits: {
            type: "array",
            items: {
              type: "object",
              properties: {
                oldText: { type: "string", description: "Exact unique text to replace." },
                newText: { type: "string", description: "Replacement text." },
              },
              required: ["oldText", "newText"],
            },
          },
          note: { type: "string", description: "Optional short revision summary." },
        },
        required: ["docId", "baseRevision", "edits"],
      },
      async execute(_id, params) {
        try {
          const data = await callDocs({
            action: "edit",
            docId: params?.docId,
            baseRevision: params?.baseRevision,
            edits: params?.edits,
            note: params?.note,
          });
          return {
            content: [
              {
                type: "text",
                text: `Updated document ${data.id} ("${data.title}") to revision ${data.revision}.`,
              },
            ],
            details: data,
          };
        } catch (e) {
          return { content: [{ type: "text", text: `doc_edit error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("doc_comment")) {
    pi.registerTool({
      name: "doc_comment",
      label: "Comment on document",
      description:
        'Add a comment thread ("create"), reply to an existing thread ("reply"), or resolve a thread ("resolve") on a document.',
      promptSnippet: "Create, reply to, or resolve a comment thread on a document",
      parameters: {
        type: "object",
        properties: {
          docId: { type: "string", description: "Document ID (doc-xxxx)." },
          op: { type: "string", enum: ["create", "reply", "resolve"], description: "Operation (default create)." },
          threadId: { type: "string", description: "Thread ID (required for reply/resolve)." },
          quote: { type: "string", description: "Optional passage quoted from the document (for create)." },
          body: { type: "string", description: "Comment or reply text." },
        },
        required: ["docId"],
      },
      async execute(_id, params) {
        try {
          const op = params?.op || "create";
          const data = await callDocs({
            action: "comment",
            docId: params?.docId,
            op,
            threadId: params?.threadId,
            quote: params?.quote,
            body: params?.body,
          });
          const tid = data.thread?.id || params?.threadId || "";
          return {
            content: [{ type: "text", text: `Document comment (${op}) succeeded on thread ${tid}.` }],
            details: data,
          };
        } catch (e) {
          return { content: [{ type: "text", text: `doc_comment error: ${e.message}` }], isError: true };
        }
      },
    });
  }
}
