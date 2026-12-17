import { useEffect, useRef, useState } from "react";
import {
  LuCheck,
  LuDownload,
  LuEye,
  LuFileText,
  LuPencil,
  LuPlus,
  LuSave,
  LuTrash2,
  LuX,
} from "react-icons/lu";
import { Streamdown } from "streamdown";

export type Canvas = {
  id: string;
  title: string;
  content: string;
  revision: number;
  status: string;
  active_call: string | null;
  updated_at: string;
  persisted: boolean;
};

async function request(url: string, method: string, body?: unknown) {
  const res = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Canvas request failed");
  return data;
}

export function useSessionCanvases(
  sessionId: string,
  open: boolean,
  setOpen: (open: boolean) => void,
) {
  const [rows, setRows] = useState<Canvas[]>([]);
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [title, setTitle] = useState("");
  const [base, setBase] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [connected, setConnected] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const editingRef = useRef(editing);
  editingRef.current = editing;
  const setOpenRef = useRef(setOpen);
  setOpenRef.current = setOpen;
  const lastActiveCall = useRef<string | null>(null);
  const updates = useRef(0);
  const viewport = useRef<HTMLDivElement>(null);
  const follow = useRef(true);

  const root = `/api/sessions/${encodeURIComponent(sessionId)}/canvases`;
  const canvas = rows.find((row) => row.id === selected);

  useEffect(() => {
    setRows([]);
    setSelected("");
    setOpenRef.current(false);
    setEditing(false);
    setError("");
    setConfirmDelete(false);
    lastActiveCall.current = null;

    const source = new EventSource(root + "/events");
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.onmessage = (event) => {
      const data = JSON.parse(event.data);
      updates.current++;
      if (data.type === "snapshot") {
        setRows(data.canvases);
        return;
      }
      if (data.type === "delete") {
        setRows((prev) => prev.filter((row) => row.id !== data.id));
        return;
      }
      const row = data.canvas as Canvas;
      setRows((prev) => [row, ...prev.filter((item) => item.id !== row.id)]);
      // Follow an agent's new document unless a different canvas is being edited.
      if (
        data.type === "create" ||
        data.type === "focus" ||
        (row.status === "writing" && row.active_call !== lastActiveCall.current)
      ) {
        lastActiveCall.current = row.active_call;
        if (!editingRef.current) {
          setOpenRef.current(true);
          setSelected(row.id);
        }
      }
    };
    return () => source.close();
  }, [root]);

  // Load the list independently of the live stream; refresh on opening and while reconnecting.
  useEffect(() => {
    let disposed = false;
    const load = async () => {
      const version = updates.current;
      try {
        const data = await request(root, "GET");
        if (!disposed && version === updates.current) {
          setRows(data);
          setError("");
        }
      } catch (e) {
        if (!disposed) setError((e as Error).message);
      }
    };
    void load();
    const timer = !connected ? setInterval(() => void load(), 5000) : undefined;
    return () => {
      disposed = true;
      if (timer) clearInterval(timer);
    };
  }, [root, open, connected]);

  useEffect(() => {
    if (!editing && !rows.some((row) => row.id === selected)) {
      setSelected(rows[0]?.id ?? "");
    }
  }, [rows, selected, editing]);

  useEffect(() => {
    if (canvas?.active_call && follow.current && viewport.current) {
      viewport.current.scrollTop = viewport.current.scrollHeight;
    }
  }, [canvas?.content, canvas?.active_call]);

  const selectCanvas = (id: string) => {
    setSelected(id);
    setConfirmDelete(false);
    setError("");
    follow.current = true;
  };

  const beginEdit = () => {
    if (!canvas) return;
    setDraft(canvas.content);
    setTitle(canvas.title);
    setBase(canvas.revision);
    setEditing(true);
    setConfirmDelete(false);
    setError("");
  };

  const cancelEdit = () => {
    setEditing(false);
    setError("");
  };

  const save = async () => {
    if (!canvas) return;
    setBusy(true);
    setError("");
    try {
      const row = await request(root + "/" + canvas.id, "PUT", {
        revision: base,
        title,
        content: draft,
      });
      setRows((prev) => [row, ...prev.filter((x) => x.id !== row.id)]);
      setEditing(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    setBusy(true);
    setError("");
    try {
      const row = await request(root, "POST", { title: "Untitled document" });
      setRows((prev) => [row, ...prev.filter((x) => x.id !== row.id)]);
      setSelected(row.id);
      setOpenRef.current(true);
      setDraft("");
      setTitle(row.title);
      setBase(row.revision);
      setEditing(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!canvas) return;
    setBusy(true);
    try {
      await request(root + "/" + canvas.id, "DELETE", { revision: canvas.revision });
      setRows((prev) => prev.filter((x) => x.id !== canvas.id));
      setSelected("");
      setConfirmDelete(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const store = async () => {
    if (!canvas) return;
    setBusy(true);
    setError("");
    try {
      const row = await request(root + "/" + canvas.id + "/persist", "POST");
      setRows((prev) => [row, ...prev.filter((x) => x.id !== row.id)]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const download = () => {
    if (!canvas) return;
    const url = URL.createObjectURL(
      new Blob([editing ? draft : canvas.content], { type: "text/markdown;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download =
      ((editing ? title : canvas.title).replace(/[\\/:*?"<>|]/g, "_") || "canvas") + ".md";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return {
    rows,
    selected,
    canvas,
    editing,
    draft,
    setDraft,
    title,
    setTitle,
    base,
    error,
    busy,
    connected,
    confirmDelete,
    setConfirmDelete,
    viewport,
    follow,
    selectCanvas,
    beginEdit,
    cancelEdit,
    save,
    create,
    remove,
    store,
    download,
  };
}

export type SessionCanvasesState = ReturnType<typeof useSessionCanvases>;

function statusMeta(canvas: Canvas): { label: string; tone: string } {
  if (canvas.active_call) {
    return { label: "Writing live", tone: "bg-accent/15 text-accent" };
  }
  if (canvas.status === "edited") {
    return { label: "Edited by you", tone: "bg-fg/10 text-fg-muted" };
  }
  if (canvas.status === "interrupted") {
    return { label: "Partial draft retained", tone: "bg-warn/15 text-warn" };
  }
  if (canvas.persisted) {
    return { label: "Auto-saved", tone: "bg-ok/15 text-ok" };
  }
  return { label: "Temporary", tone: "bg-fg/10 text-fg-subtle" };
}

export function CanvasPanelView({
  state,
  docked = true,
  onClose,
}: {
  state: SessionCanvasesState;
  docked?: boolean;
  onClose?: () => void;
}) {
  const {
    rows,
    selected,
    canvas,
    editing,
    draft,
    setDraft,
    title,
    setTitle,
    base,
    error,
    busy,
    connected,
    confirmDelete,
    setConfirmDelete,
    viewport,
    follow,
    selectCanvas,
    beginEdit,
    cancelEdit,
    save,
    create,
    remove,
    store,
    download,
  } = state;

  const meta = canvas ? statusMeta(canvas) : null;

  return (
    <section
      aria-label="Session canvas workspace"
      className={
        docked
          ? "flex min-h-0 flex-1 flex-col bg-canvas text-fg"
          : "canvas-panel flex min-h-0 flex-col bg-canvas text-fg"
      }
    >
      {/* Compact panel toolbar — matches KanbanPanel / FilesPanel / SubagentsPanel */}
      <div className="flex shrink-0 items-center gap-1.5 border-b border-line bg-surface px-2.5 py-1.5">
        <LuFileText className="h-3.5 w-3.5 shrink-0 text-accent" />
        <select
          aria-label="Select canvas"
          value={selected}
          disabled={editing}
          onChange={(e) => selectCanvas(e.target.value)}
          className="min-w-0 flex-1 truncate rounded-md border border-line bg-canvas px-1.5 py-0.5 text-[11px] font-medium text-fg outline-none focus:border-accent disabled:opacity-50"
        >
          <option value="" disabled>
            {rows.length ? "Choose a canvas" : "No canvases yet"}
          </option>
          {rows.map((row) => (
            <option key={row.id} value={row.id}>
              {row.title}
              {row.persisted ? "" : " (temporary)"}
            </option>
          ))}
        </select>

        <button
          type="button"
          disabled={editing || busy}
          aria-label="New canvas"
          title="New canvas"
          onClick={() => void create()}
          className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:pointer-events-none disabled:opacity-35"
        >
          <LuPlus className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          aria-label={canvas?.persisted ? "Canvas stored" : "Store canvas"}
          title={canvas?.persisted ? "Stored — edits auto-save" : "Store canvas permanently"}
          disabled={!canvas || canvas.persisted || busy || editing}
          onClick={() => void store()}
          className={`rounded p-1 transition disabled:pointer-events-none disabled:opacity-35 ${
            canvas?.persisted
              ? "text-ok"
              : "text-fg-faint hover:bg-fg/10 hover:text-fg"
          }`}
        >
          {canvas?.persisted ? (
            <LuCheck className="h-3.5 w-3.5" />
          ) : (
            <LuSave className="h-3.5 w-3.5" />
          )}
        </button>

        <button
          type="button"
          aria-label="Download canvas"
          title="Download Markdown"
          disabled={!canvas}
          onClick={download}
          className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:pointer-events-none disabled:opacity-35"
        >
          <LuDownload className="h-3.5 w-3.5" />
        </button>

        {!docked && onClose && (
          <button
            type="button"
            aria-label="Close canvas"
            title="Close canvas"
            disabled={editing}
            onClick={onClose}
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:pointer-events-none disabled:opacity-35"
          >
            <LuX className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {!connected && (
        <p className="shrink-0 border-b border-warn/20 bg-warn/10 px-3 py-1.5 text-[11px] text-warn">
          Reconnecting to live canvas…
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="shrink-0 border-b border-danger/20 bg-danger/10 px-3 py-1.5 text-[11px] text-danger"
        >
          {error}
        </p>
      )}

      {canvas ? (
        <>
          {/* Document title & status strip */}
          <div className="shrink-0 border-b border-line/60 bg-canvas px-4 py-3">
            {editing ? (
              <input
                aria-label="Canvas title"
                maxLength={200}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-sm font-medium text-fg outline-none focus:border-accent"
              />
            ) : (
              <h3 className="truncate text-base font-semibold leading-snug text-fg">
                {canvas.title}
              </h3>
            )}
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-fg-faint">
              {meta && (
                <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${meta.tone}`}>
                  {meta.label}
                </span>
              )}
              <span>
                {canvas.persisted ? "Stored" : "Not stored — lost on server restart"}
              </span>
              <span className="font-mono text-[10px]">· r{canvas.revision}</span>
            </div>
          </div>

          {editing && canvas.revision !== base && (
            <p className="shrink-0 border-b border-warn/20 bg-warn/10 px-3 py-1.5 text-[11px] text-warn">
              This document changed. Your draft is preserved here; copy it before cancelling to
              read the latest version.
            </p>
          )}

          {editing ? (
            <textarea
              aria-label="Edit canvas content"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              spellCheck
              className="min-h-0 flex-1 w-full resize-none bg-canvas px-4 py-3 font-mono text-xs leading-relaxed text-fg outline-none"
            />
          ) : (
            <div
              ref={viewport}
              className="canvas-document prose prose-sm min-h-0 flex-1 max-w-none overflow-y-auto px-4 py-4 text-fg"
              onScroll={(e) => {
                const el = e.currentTarget;
                follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
              }}
            >
              {canvas.content ? (
                <Streamdown>{canvas.content}</Streamdown>
              ) : (
                <div className="flex h-full min-h-[160px] flex-col items-center justify-center text-center text-xs text-fg-faint">
                  A blank page. Ask the agent to write here, or start editing.
                </div>
              )}
            </div>
          )}

          <footer className="flex shrink-0 flex-wrap items-center gap-2 border-t border-line bg-surface px-3 py-2">
            {editing ? (
              <>
                <button
                  type="button"
                  disabled={
                    busy || !title.trim() || canvas.revision !== base || !!canvas.active_call
                  }
                  onClick={() => void save()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-canvas transition hover:opacity-90 disabled:pointer-events-none disabled:opacity-40"
                >
                  <LuCheck className="h-3.5 w-3.5" />
                  {canvas.persisted ? "Save changes" : "Apply changes"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={cancelEdit}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg disabled:pointer-events-none disabled:opacity-40"
                >
                  <LuEye className="h-3.5 w-3.5" />
                  Cancel edit
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={!!canvas.active_call || busy}
                  onClick={beginEdit}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs font-medium text-fg transition hover:bg-fg/5 disabled:pointer-events-none disabled:opacity-40"
                >
                  <LuPencil className="h-3.5 w-3.5" />
                  Edit inline
                </button>
                <button
                  type="button"
                  disabled={!!canvas.active_call || busy}
                  aria-label="Delete canvas"
                  title="Delete canvas"
                  onClick={() => setConfirmDelete(true)}
                  className="rounded-lg p-1.5 text-fg-faint transition hover:bg-danger/10 hover:text-danger disabled:pointer-events-none disabled:opacity-40"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
                {confirmDelete && (
                  <span className="ml-auto flex items-center gap-1.5 text-xs text-danger">
                    <span>Delete this document?</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void remove()}
                      className="rounded-md bg-danger px-2 py-1 text-xs font-medium text-white transition hover:opacity-90 disabled:opacity-40"
                    >
                      Delete
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(false)}
                      className="rounded-md border border-line px-2 py-1 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg"
                    >
                      Keep
                    </button>
                  </span>
                )}
              </>
            )}
          </footer>
        </>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 py-10 text-center">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-accent">
            <LuFileText className="h-5 w-5" />
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-medium text-fg">A place for your documents</h3>
            <p className="max-w-xs text-xs text-fg-subtle">
              Ask the agent to create a canvas, or start a document here.
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => void create()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-canvas transition hover:opacity-90 disabled:pointer-events-none disabled:opacity-40"
          >
            <LuPlus className="h-3.5 w-3.5" />
            Create canvas
          </button>
        </div>
      )}
    </section>
  );
}

export function CanvasPanelOverlay({
  state,
  open,
  setOpen,
  showToggle = false,
}: {
  state: SessionCanvasesState;
  open: boolean;
  setOpen: (open: boolean) => void;
  showToggle?: boolean;
}) {
  return (
    <div className={`session-canvases ${open ? "is-open" : ""}`}>
      {showToggle && (
        <button
          type="button"
          className="canvas-toggle"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          aria-label="Session canvases"
          title="Session canvases"
        >
          <LuFileText />
        </button>
      )}
      {open && (
        <CanvasPanelView
          state={state}
          docked={false}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
  );
}

export function CanvasPanel({
  sessionId,
  open,
  setOpen,
  showToggle = true,
}: {
  sessionId: string;
  open: boolean;
  setOpen: (open: boolean) => void;
  showToggle?: boolean;
}) {
  const state = useSessionCanvases(sessionId, open, setOpen);
  return (
    <CanvasPanelOverlay
      state={state}
      open={open}
      setOpen={setOpen}
      showToggle={showToggle}
    />
  );
}
