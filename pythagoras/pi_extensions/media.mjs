/**
 * Portal-internal pi extension providing image/video generation, editing,
 * and inline chat media display tools (`generate_image`, `edit_image`,
 * `generate_video`, `show_image`, `show_video`).
 */

export default function mediaExtension(pi) {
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

  async function callMedia(payload) {
    const res = await fetch(`${portalUrl}/api/internal/media`, {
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

  if (!excluded.has("generate_image")) {
    pi.registerTool({
      name: "generate_image",
      label: "Generate image",
      description:
        "Generate a new image from a text prompt using the configured image model, save it under generated/ in this workspace, and show it inline in chat.",
      promptSnippet: "Generate an image from a prompt and display it in chat",
      parameters: {
        type: "object",
        properties: {
          prompt: { type: "string", description: "Detailed description of the image to generate." },
          title: { type: "string", description: "Short caption/title for the card." },
          size: { type: "string", description: 'Optional size as WIDTHxHEIGHT (e.g. "1024x1024").' },
          seed: { type: "integer", description: "Optional seed (-1 for random)." },
          steps: { type: "integer", description: "Optional sampling steps (for sd.cpp servers)." },
          negativePrompt: { type: "string", description: "Optional negative prompt." },
          references: {
            type: "array",
            items: { type: "string" },
            description: "Optional workspace paths of reference images to guide generation.",
          },
        },
        required: ["prompt"],
      },
      async execute(_id, params) {
        try {
          const data = await callMedia({ action: "generate_image", ...params });
          const m = data.media || data.item;
          return {
            content: [
              {
                type: "text",
                text: `Generated image "${m.title}" saved at ${m.relPath || m.filename} (${m.id}) and displayed in chat.`,
              },
            ],
            details: { media: m },
          };
        } catch (e) {
          return { content: [{ type: "text", text: `generate_image error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("edit_image")) {
    pi.registerTool({
      name: "edit_image",
      label: "Edit image",
      description:
        "Edit one or more existing images in the workspace without modifying originals; saves the new image under generated/ and shows it inline in chat.",
      promptSnippet: "Edit an existing workspace image and display the result",
      parameters: {
        type: "object",
        properties: {
          prompt: { type: "string", description: "What to change in the image." },
          path: { type: "string", description: "Workspace path of the image to edit." },
          paths: {
            type: "array",
            items: { type: "string" },
            description: "Multiple workspace image paths (if editing with multiple references).",
          },
          title: { type: "string", description: "Optional caption for the new image." },
          size: { type: "string", description: 'Optional size as WIDTHxHEIGHT.' },
          strength: { type: "number", description: "Optional edit strength (0..1)." },
        },
        required: ["prompt"],
      },
      async execute(_id, params) {
        try {
          const data = await callMedia({ action: "edit_image", ...params });
          const m = data.media || data.item;
          return {
            content: [
              {
                type: "text",
                text: `Edited image "${m.title}" saved at ${m.relPath || m.filename} (${m.id}) and displayed in chat.`,
              },
            ],
            details: { media: m },
          };
        } catch (e) {
          return { content: [{ type: "text", text: `edit_image error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("generate_video")) {
    pi.registerTool({
      name: "generate_video",
      label: "Generate video",
      description:
        "Generate a short video clip from a prompt (optionally starting from a workspace image frame), save under generated/, and show it inline in chat.",
      promptSnippet: "Generate a video clip and display it in chat",
      parameters: {
        type: "object",
        properties: {
          prompt: { type: "string", description: "Description of the video clip." },
          title: { type: "string", description: "Short title for the video card." },
          imagePath: { type: "string", description: "Optional workspace image path to use as starting frame." },
          size: { type: "string", description: 'Optional size as WIDTHxHEIGHT (e.g. "832x480").' },
          frames: { type: "integer", description: "Optional frame count." },
          fps: { type: "integer", description: "Optional frames per second." },
        },
        required: ["prompt"],
      },
      async execute(_id, params) {
        try {
          const data = await callMedia({ action: "generate_video", ...params });
          const m = data.media || data.item;
          return {
            content: [
              {
                type: "text",
                text: `Generated video "${m.title}" saved at ${m.relPath || m.filename} (${m.id}) and displayed in chat.`,
              },
            ],
            details: { media: m },
          };
        } catch (e) {
          return { content: [{ type: "text", text: `generate_video error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("show_image")) {
    pi.registerTool({
      name: "show_image",
      label: "Show image",
      description: "Display an existing PNG, JPEG, GIF, or WebP file from this workspace inline in the chat.",
      promptSnippet: "Display an existing workspace image inline in chat",
      parameters: {
        type: "object",
        properties: {
          path: { type: "string", description: "Workspace path of the image." },
          title: { type: "string", description: "Optional caption." },
        },
        required: ["path"],
      },
      async execute(_id, params) {
        try {
          const data = await callMedia({ action: "show_image", path: params?.path, title: params?.title });
          const m = data.media;
          return {
            content: [{ type: "text", text: `Displayed image "${m.title}" (${m.relPath}) in chat.` }],
            details: { media: m },
          };
        } catch (e) {
          return { content: [{ type: "text", text: `show_image error: ${e.message}` }], isError: true };
        }
      },
    });
  }

  if (!excluded.has("show_video")) {
    pi.registerTool({
      name: "show_video",
      label: "Show video",
      description: "Display an existing MP4 or WebM video file from this workspace inline in the chat.",
      promptSnippet: "Display an existing workspace video inline in chat",
      parameters: {
        type: "object",
        properties: {
          path: { type: "string", description: "Workspace path of the video." },
          title: { type: "string", description: "Optional caption." },
        },
        required: ["path"],
      },
      async execute(_id, params) {
        try {
          const data = await callMedia({ action: "show_video", path: params?.path, title: params?.title });
          const m = data.media;
          return {
            content: [{ type: "text", text: `Displayed video "${m.title}" (${m.relPath}) in chat.` }],
            details: { media: m },
          };
        } catch (e) {
          return { content: [{ type: "text", text: `show_video error: ${e.message}` }], isError: true };
        }
      },
    });
  }
}
