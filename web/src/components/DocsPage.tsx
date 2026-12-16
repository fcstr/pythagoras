import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  LuBookOpen,
  LuCheck,
  LuColumns2,
  LuDownload,
  LuEye,
  LuFilePlus,
  LuHistory,
  LuMessageSquare,
  LuPencil,
  LuRefreshCw,
  LuRotateCcw,
  LuSave,
  LuSearch,
  LuTrash2,
  LuUpload,
  LuX,
} from "react-icons/lu";
import { Streamdown } from "streamdown";
import {
  api,
  type DocDetail,
  type DocFolder,
  type DocSummary,
  type DocThread,
} from "../api";
import { CodeBlock } from "./CodeBlock";
import { ConfirmDialog, Modal } from "./Modal";

const STREAMDOWN_COMPONENTS = { pre: CodeBlock };

function fmtWhen(iso: string): string {
  try {
    const dt = new Date(iso.includes("T") ? iso : iso.replace(" ", "T") + "Z");
    const mins = Math.round((Date.now() - dt.getTime()) / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins}m ago`;
    if (mins < 60 * 24) return `${Math.round(mins / 60)}h ago`;
    return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  } catch {
    return iso;
  }
}

export function DocsPage() {
  const [folders, setFolders] = useState<DocFolder[]>([]);
  const [selectedFolder, setSelectedFolder] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [loadingList, setLoadingList] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [activeId, setActiveId] = useState<string | null>(null);
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [draft, setDraft] = useState("");
  const [loadingDoc, setLoadingDoc] = useState(false);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [viewMode, setViewMode] = useState<"split" | "edit" | "preview">("split");

  const [renaming, setRenaming] = useState(false);
  const [renameTitle, setRenameTitle] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newFolder, setNewFolder] = useState("");

  const [sideTab, setSideTab] = useState<null | "comments" | "history">(null);
  const [commentQuote, setCommentQuote] = useState("");
  const [commentBody, setCommentBody] = useState("");
  const [replyTarget, setReplyTarget] = useState<string | null>(null);
  const [replyBody, setReplyBody] = useState("");
  const [previewRev, setPreviewRev] = useState<{ revision: number; markdown: string } | null>(null);

  const uploadRef = useRef<HTMLInputElement>(null);
  const dirtyRef = useRef(false);
  const dirty = doc !== null && draft !== doc.markdown;
  dirtyRef.current = dirty;

  const loadList = useCallback(async (q = query) => {
    try {
      const r = await api.docs(q);
      setFolders(r.folders);
      setNewFolder((cur) => cur || r.folders[0]?.path || "");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingList(false);
    }
  }, [query]);

  const loadDoc = useCallback(async (id: string, opts?: { preserveDraft?: boolean }) => {
    setLoadingDoc(true);
    setConflict(false);
    setPreviewRev(null);
    try {
      const next = await api.doc(id);
      setDoc(next);
      if (!opts?.preserveDraft) setDraft(next.markdown);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingDoc(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  // Live SSE updates when agents or other tabs create/edit/comment on documents.
  useEffect(() => {
    const es = new EventSource("/api/docs/events");
    es.onmessage = (m) => {
      try {
        const ev = JSON.parse(m.data) as { kind?: string; docId?: string };
        void loadList();
        if (ev.docId && ev.docId === activeId) {
          if (ev.kind === "deleted") {
            setDoc(null);
            setActiveId(null);
          } else if (ev.kind === "threads") {
            void loadDoc(ev.docId, { preserveDraft: true });
          } else if (!dirtyRef.current) {
            void loadDoc(ev.docId);
          }
        }
      } catch {
        // ignore malformed event
      }
    };
    return () => es.close();
  }, [activeId, loadList, loadDoc]);

  const selectDoc = (id: string) => {
    setActiveId(id);
    setRenaming(false);
    void loadDoc(id);
  };

  const saveDoc = useCallback(
    async (force = false) => {
      if (!doc || saving) return;
      setSaving(true);
      setError(null);
      try {
        const updated = await api.saveDoc(doc.id, {
          markdown: draft,
          base: doc.revision,
          force,
        });
        setDoc(updated);
        setDraft(updated.markdown);
        setConflict(false);
        void loadList();
      } catch (e) {
        const msg = (e as Error).message;
        if (msg.includes("revision_mismatch")) {
          setConflict(true);
        } else {
          setError(msg);
        }
      } finally {
        setSaving(false);
      }
    },
    [doc, draft, saving, loadList],
  );

  // Ctrl/Cmd+S saves active document.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        if (!doc || !dirty) return;
        e.preventDefault();
        void saveDoc(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doc, dirty, saveDoc]);

  const visibleDocs = useMemo(() => {
    const list: (DocSummary & { folderName: string })[] = [];
    for (const f of folders) {
      if (selectedFolder !== "all" && f.path !== selectedFolder) continue;
      for (const d of f.documents) {
        list.push({ ...d, folderName: f.name });
      }
    }
    return list;
  }, [folders, selectedFolder]);

  const createDocument = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || !newFolder) return;
    setError(null);
    try {
      const created = await api.createDoc({ folder: newFolder, title: newTitle.trim() });
      setCreating(false);
      setNewTitle("");
      await loadList();
      setActiveId(created.id);
      setDoc(created);
      setDraft(created.markdown);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleUpload = async (file: File) => {
    const targetFolder = selectedFolder !== "all" ? selectedFolder : folders[0]?.path;
    if (!targetFolder) return;
    setError(null);
    try {
      const text = await file.text();
      const title = file.name.replace(/\.md$/i, "");
      const created = await api.createDoc({
        folder: targetFolder,
        title: title || "Uploaded document",
        filename: file.name,
        markdown: text,
      });
      await loadList();
      setActiveId(created.id);
      setDoc(created);
      setDraft(created.markdown);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const openThreadsCount = doc ? doc.threads.filter((t) => !t.resolved).length : 0;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {error && (
        <div className="flex shrink-0 items-center justify-between gap-2 bg-danger/10 px-4 py-2 text-xs text-danger">
          <span className="min-w-0 truncate">{error}</span>
          <button type="button" onClick={() => setError(null)} className="shrink-0">
            <LuX className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left library sidebar */}
        <aside className="flex w-72 shrink-0 flex-col border-r border-line bg-surface/50">
          <div className="border-b border-line p-3">
            <div className="flex items-center gap-2">
              <LuBookOpen className="h-4 w-4 text-accent" />
              <h2 className="text-sm font-semibold text-fg">Documents</h2>
              <div className="ml-auto flex items-center gap-1">
                <input
                  ref={uploadRef}
                  type="file"
                  accept=".md,.markdown,text/markdown,text/plain"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUpload(f);
                    e.target.value = "";
                  }}
                />
                <button
                  type="button"
                  onClick={() => uploadRef.current?.click()}
                  title="Upload Markdown file"
                  className="rounded-lg border border-line p-1.5 text-fg-muted transition hover:bg-fg/5 hover:text-fg"
                >
                  <LuUpload className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setCreating(true)}
                  title="New document"
                  className="inline-flex items-center gap-1 rounded-lg bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 hover:bg-accent/25"
                >
                  <LuFilePlus className="h-3.5 w-3.5" /> New
                </button>
              </div>
            </div>

            <div className="relative mt-2.5">
              <LuSearch className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search documents…"
                className="w-full rounded-lg border border-line bg-raised/60 py-1.5 pl-8 pr-2.5 text-xs text-fg outline-none placeholder:text-fg-faint focus:border-accent/60"
              />
            </div>

            {folders.length > 1 && (
              <select
                aria-label="Filter by workspace"
                value={selectedFolder}
                onChange={(e) => setSelectedFolder(e.target.value)}
                className="mt-2 w-full rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent/60"
              >
                <option value="all" className="bg-surface text-fg">
                  All workspaces ({folders.reduce((s, f) => s + f.documents.length, 0)})
                </option>
                {folders.map((f) => (
                  <option key={f.path} value={f.path} className="bg-surface text-fg">
                    {f.name} ({f.documents.length})
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-2">
            {loadingList ? (
              <p className="flex items-center gap-2 px-2 py-4 text-xs text-fg-subtle">
                <LuRefreshCw className="h-3 w-3 animate-spin" /> Loading…
              </p>
            ) : visibleDocs.length === 0 ? (
              <p className="px-2 py-8 text-center text-xs text-fg-faint">
                No documents yet. Create one or ask an agent to write one with{" "}
                <code className="font-mono">doc_create</code>.
              </p>
            ) : (
              <ul className="space-y-1">
                {visibleDocs.map((d) => (
                  <li key={d.id}>
                    <button
                      type="button"
                      onClick={() => selectDoc(d.id)}
                      className={`w-full rounded-xl border px-3 py-2 text-left transition ${
                        activeId === d.id
                          ? "border-accent/40 bg-accent/10 text-fg"
                          : "border-transparent bg-raised/30 text-fg-muted hover:border-line hover:bg-fg/5 hover:text-fg"
                      }`}
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="min-w-0 flex-1 truncate text-sm font-medium text-fg">
                          {d.title}
                        </span>
                        {d.openThreads > 0 && (
                          <span className="shrink-0 rounded-full bg-warn/15 px-1.5 py-0.5 text-[10px] font-medium text-warn">
                            {d.openThreads}
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 truncate font-mono text-[10px] text-fg-faint">
                        {d.folderName} · {d.filename} · r{d.revision} · {fmtWhen(d.updatedAt)}
                      </p>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        {/* Center editor & preview */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          {!doc ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
              {loadingDoc ? (
                <p className="flex items-center gap-2 text-sm text-fg-subtle">
                  <LuRefreshCw className="h-4 w-4 animate-spin" /> Loading document…
                </p>
              ) : (
                <>
                  <LuBookOpen className="h-10 w-10 text-fg-faint/60" />
                  <p className="text-sm text-fg-muted">Select or create a Markdown document.</p>
                  <p className="max-w-sm text-xs text-fg-faint">
                    Documents are stored as real <code className="font-mono">.md</code> files inside
                    each workspace&apos;s <code className="font-mono">documents/</code> folder with
                    revisions, conflict guards, and agent-collaborative comment threads.
                  </p>
                </>
              )}
            </div>
          ) : (
            <>
              <header className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-surface/60 px-4 py-2">
                {renaming ? (
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      if (!renameTitle.trim()) return;
                      try {
                        const updated = await api.renameDoc(doc.id, renameTitle.trim());
                        setDoc(updated);
                        setRenaming(false);
                        void loadList();
                      } catch (err) {
                        setError((err as Error).message);
                      }
                    }}
                    className="flex min-w-0 flex-1 items-center gap-1.5"
                  >
                    <input
                      autoFocus
                      value={renameTitle}
                      onChange={(e) => setRenameTitle(e.target.value)}
                      className="min-w-0 flex-1 rounded-lg border border-accent/60 bg-canvas px-2 py-1 text-sm text-fg outline-none"
                    />
                    <button
                      type="submit"
                      className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-white"
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      onClick={() => setRenaming(false)}
                      className="rounded-lg px-2 py-1 text-xs text-fg-muted hover:bg-fg/10"
                    >
                      Cancel
                    </button>
                  </form>
                ) : (
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <h3 className="truncate text-sm font-semibold text-fg">{doc.title}</h3>
                      <button
                        type="button"
                        onClick={() => {
                          setRenameTitle(doc.title);
                          setRenaming(true);
                        }}
                        title="Rename document"
                        className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                      >
                        <LuPencil className="h-3 w-3" />
                      </button>
                      {dirty && (
                        <span className="rounded bg-warn/15 px-1.5 py-0.5 text-[10px] text-warn">
                          unsaved
                        </span>
                      )}
                    </div>
                    <p className="truncate font-mono text-[10px] text-fg-faint">
                      {doc.filename} · rev {doc.revision} · updated by {doc.updatedBy}{" "}
                      {fmtWhen(doc.updatedAt)}
                    </p>
                  </div>
                )}

                <div className="flex items-center gap-1 rounded-lg bg-raised/60 p-0.5 text-xs">
                  {(
                    [
                      ["edit", "Edit", LuPencil],
                      ["split", "Split", LuColumns2],
                      ["preview", "Preview", LuEye],
                    ] as const
                  ).map(([m, label, Icon]) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setViewMode(m)}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition ${
                        viewMode === m
                          ? "bg-surface text-fg shadow-sm"
                          : "text-fg-faint hover:text-fg-muted"
                      }`}
                    >
                      <Icon className="h-3 w-3" /> {label}
                    </button>
                  ))}
                </div>

                <button
                  type="button"
                  disabled={!dirty || saving}
                  onClick={() => void saveDoc(false)}
                  className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
                >
                  <LuSave className="h-3.5 w-3.5" /> {saving ? "Saving…" : "Save"}
                </button>

                <button
                  type="button"
                  onClick={() => setSideTab((s) => (s === "comments" ? null : "comments"))}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition ${
                    sideTab === "comments"
                      ? "border-accent/40 bg-accent/10 text-accent"
                      : "border-line text-fg-muted hover:text-fg"
                  }`}
                >
                  <LuMessageSquare className="h-3.5 w-3.5" />
                  <span>{openThreadsCount}</span>
                </button>

                <button
                  type="button"
                  onClick={() => setSideTab((s) => (s === "history" ? null : "history"))}
                  title="Revision history"
                  className={`rounded-lg border p-1.5 text-xs transition ${
                    sideTab === "history"
                      ? "border-accent/40 bg-accent/10 text-accent"
                      : "border-line text-fg-muted hover:text-fg"
                  }`}
                >
                  <LuHistory className="h-3.5 w-3.5" />
                </button>

                <a
                  href={`/api/docs/${encodeURIComponent(doc.id)}/download`}
                  download={doc.filename}
                  title="Download Markdown"
                  className="rounded-lg border border-line p-1.5 text-fg-muted hover:text-fg"
                >
                  <LuDownload className="h-3.5 w-3.5" />
                </a>

                <button
                  type="button"
                  onClick={() => setConfirmDelete(true)}
                  title="Delete document"
                  className="rounded-lg border border-line p-1.5 text-fg-muted hover:border-danger/40 hover:text-danger"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
              </header>

              {conflict && (
                <div className="flex flex-wrap items-center gap-2 border-b border-warn/40 bg-warn/10 px-4 py-2 text-xs text-warn">
                  <span>This document was modified elsewhere while you were editing.</span>
                  <button
                    type="button"
                    onClick={() => void loadDoc(doc.id)}
                    className="rounded-md border border-warn/40 bg-surface px-2 py-0.5 text-fg"
                  >
                    Load latest
                  </button>
                  <button
                    type="button"
                    onClick={() => void saveDoc(true)}
                    className="rounded-md bg-warn/20 px-2 py-0.5 font-medium text-warn"
                  >
                    Save mine anyway
                  </button>
                </div>
              )}

              <div className="flex min-h-0 flex-1 overflow-hidden">
                {(viewMode === "edit" || viewMode === "split") && (
                  <textarea
                    value={previewRev ? previewRev.markdown : draft}
                    readOnly={Boolean(previewRev)}
                    onChange={(e) => setDraft(e.target.value)}
                    onMouseUp={(e) => {
                      const ta = e.currentTarget;
                      const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd).trim();
                      if (sel && sel.length <= 400) setCommentQuote(sel);
                    }}
                    spellCheck={false}
                    className={`min-h-0 flex-1 resize-none bg-canvas p-4 font-mono text-xs leading-relaxed text-fg outline-none ${
                      viewMode === "split" ? "border-r border-line" : ""
                    }`}
                  />
                )}
                {(viewMode === "preview" || viewMode === "split") && (
                  <div className="md min-h-0 flex-1 overflow-y-auto px-6 py-4 text-sm leading-relaxed text-fg">
                    {previewRev && (
                      <div className="mb-3 flex items-center justify-between rounded-lg border border-accent/30 bg-accent/10 px-3 py-1.5 text-xs text-accent">
                        <span>Viewing historical revision {previewRev.revision}</span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={async () => {
                              const restored = await api.restoreDocRevision(
                                doc.id,
                                previewRev.revision,
                              );
                              setDoc(restored);
                              setDraft(restored.markdown);
                              setPreviewRev(null);
                              void loadList();
                            }}
                            className="inline-flex items-center gap-1 rounded bg-accent px-2 py-0.5 text-white"
                          >
                            <LuRotateCcw className="h-3 w-3" /> Restore
                          </button>
                          <button type="button" onClick={() => setPreviewRev(null)}>
                            Close
                          </button>
                        </div>
                      </div>
                    )}
                    <Streamdown
                      shikiTheme={["github-light", "github-dark"]}
                      components={STREAMDOWN_COMPONENTS}
                    >
                      {previewRev ? previewRev.markdown : draft}
                    </Streamdown>
                  </div>
                )}

                {sideTab === "comments" && (
                  <aside className="flex w-80 shrink-0 flex-col border-l border-line bg-surface/50">
                    <div className="flex items-center justify-between border-b border-line px-3 py-2">
                      <span className="text-xs font-medium text-fg">
                        Comments ({doc.threads.length})
                      </span>
                      <button
                        type="button"
                        onClick={() => setSideTab(null)}
                        className="text-fg-faint hover:text-fg"
                      >
                        <LuX className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="flex-1 space-y-2.5 overflow-y-auto p-3">
                      <form
                        onSubmit={async (e) => {
                          e.preventDefault();
                          if (!commentBody.trim()) return;
                          try {
                            const r = await api.createDocThread(doc.id, {
                              body: commentBody.trim(),
                              quote: commentQuote.trim(),
                            });
                            setDoc((cur) => (cur ? { ...cur, threads: r.threads } : cur));
                            setCommentBody("");
                            setCommentQuote("");
                            void loadList();
                          } catch (err) {
                            setError((err as Error).message);
                          }
                        }}
                        className="space-y-1.5 rounded-xl border border-line bg-raised/40 p-2.5"
                      >
                        {commentQuote && (
                          <div className="flex items-start gap-1 rounded border-l-2 border-accent bg-surface/60 px-2 py-1 text-[11px] text-fg-muted">
                            <span className="min-w-0 flex-1 truncate">&ldquo;{commentQuote}&rdquo;</span>
                            <button
                              type="button"
                              onClick={() => setCommentQuote("")}
                              className="text-fg-faint hover:text-fg"
                            >
                              <LuX className="h-3 w-3" />
                            </button>
                          </div>
                        )}
                        <textarea
                          rows={2}
                          value={commentBody}
                          onChange={(e) => setCommentBody(e.target.value)}
                          placeholder="Add a comment (select text in editor to quote)…"
                          className="w-full resize-none rounded-lg border border-line bg-canvas px-2 py-1.5 text-xs text-fg outline-none focus:border-accent/60"
                        />
                        <button
                          type="submit"
                          disabled={!commentBody.trim()}
                          className="rounded-lg bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/25 disabled:opacity-40"
                        >
                          Comment
                        </button>
                      </form>

                      {doc.threads.map((th: DocThread) => (
                        <div
                          key={th.id}
                          className={`space-y-2 rounded-xl border p-2.5 text-xs ${
                            th.resolved
                              ? "border-line/60 bg-raised/20 opacity-70"
                              : "border-line bg-raised/40"
                          }`}
                        >
                          {th.quote && (
                            <blockquote className="border-l-2 border-accent/60 pl-2 text-[11px] italic text-fg-muted">
                              &ldquo;{th.quote}&rdquo;
                            </blockquote>
                          )}
                          <div className="space-y-1.5">
                            {th.comments.map((c) => (
                              <div key={c.id}>
                                <span className="font-medium text-fg">{c.author}</span>
                                <span className="ml-1.5 text-[10px] text-fg-faint">
                                  {fmtWhen(c.createdAt)}
                                </span>
                                <p className="mt-0.5 whitespace-pre-wrap text-fg-muted">{c.body}</p>
                              </div>
                            ))}
                          </div>
                          {replyTarget === th.id && !th.resolved && (
                            <form
                              onSubmit={async (e) => {
                                e.preventDefault();
                                if (!replyBody.trim()) return;
                                try {
                                  const r = await api.replyDocThread(
                                    doc.id,
                                    th.id,
                                    replyBody.trim(),
                                  );
                                  setDoc((cur) => (cur ? { ...cur, threads: r.threads } : cur));
                                  setReplyBody("");
                                  setReplyTarget(null);
                                } catch (err) {
                                  setError((err as Error).message);
                                }
                              }}
                              className="space-y-1 pt-1"
                            >
                              <input
                                autoFocus
                                value={replyBody}
                                onChange={(e) => setReplyBody(e.target.value)}
                                placeholder="Write a reply…"
                                className="w-full rounded border border-line bg-canvas px-2 py-1 text-xs text-fg outline-none focus:border-accent"
                              />
                              <div className="flex justify-end gap-1">
                                <button
                                  type="button"
                                  onClick={() => setReplyTarget(null)}
                                  className="px-2 py-0.5 text-[11px] text-fg-muted"
                                >
                                  Cancel
                                </button>
                                <button
                                  type="submit"
                                  className="rounded bg-accent px-2 py-0.5 text-[11px] text-white"
                                >
                                  Reply
                                </button>
                              </div>
                            </form>
                          )}
                          <div className="flex items-center gap-2 pt-1 text-[11px] text-fg-faint">
                            {!th.resolved && (
                              <button
                                type="button"
                                onClick={() => setReplyTarget(th.id)}
                                className="hover:text-fg"
                              >
                                Reply
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={async () => {
                                const r = th.resolved
                                  ? await api.reopenDocThread(doc.id, th.id)
                                  : await api.resolveDocThread(doc.id, th.id);
                                setDoc((cur) => (cur ? { ...cur, threads: r.threads } : cur));
                                void loadList();
                              }}
                              className="inline-flex items-center gap-0.5 hover:text-accent"
                            >
                              <LuCheck className="h-3 w-3" />
                              {th.resolved ? "Reopen" : "Resolve"}
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                const r = await api.deleteDocThread(doc.id, th.id);
                                setDoc((cur) => (cur ? { ...cur, threads: r.threads } : cur));
                                void loadList();
                              }}
                              className="ml-auto hover:text-danger"
                            >
                              Delete
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </aside>
                )}

                {sideTab === "history" && (
                  <aside className="flex w-72 shrink-0 flex-col border-l border-line bg-surface/50">
                    <div className="flex items-center justify-between border-b border-line px-3 py-2">
                      <span className="text-xs font-medium text-fg">
                        Revisions ({doc.revisions.length})
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setSideTab(null);
                          setPreviewRev(null);
                        }}
                        className="text-fg-faint hover:text-fg"
                      >
                        <LuX className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <ul className="flex-1 space-y-1 overflow-y-auto p-2">
                      {doc.revisions.map((rv) => (
                        <li key={rv.revision}>
                          <button
                            type="button"
                            onClick={async () => {
                              try {
                                const full = await api.docRevision(doc.id, rv.revision);
                                setPreviewRev({
                                  revision: full.revision,
                                  markdown: full.markdown,
                                });
                              } catch (err) {
                                setError((err as Error).message);
                              }
                            }}
                            className={`w-full rounded-lg border px-2.5 py-2 text-left text-xs transition ${
                              previewRev?.revision === rv.revision
                                ? "border-accent/40 bg-accent/10"
                                : "border-transparent bg-raised/30 hover:border-line"
                            }`}
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-mono font-medium text-fg">
                                rev {rv.revision}
                              </span>
                              <span className="text-[10px] text-fg-faint">
                                {fmtWhen(rv.createdAt)}
                              </span>
                            </div>
                            <p className="mt-0.5 text-[11px] text-fg-muted">
                              {rv.author}
                              {rv.note ? ` · ${rv.note}` : ""}
                            </p>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </aside>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      {creating && (
        <Modal title="New document" onClose={() => setCreating(false)}>
          <form onSubmit={createDocument} className="space-y-3">
            <label className="block">
              <span className="text-xs text-fg-muted">Workspace folder</span>
              <select
                value={newFolder}
                onChange={(e) => setNewFolder(e.target.value)}
                className="mt-1 w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none"
              >
                {folders.map((f) => (
                  <option key={f.path} value={f.path} className="bg-surface text-fg">
                    {f.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">Title</span>
              <input
                autoFocus
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="Architecture Notes"
                className="mt-1 w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none focus:border-accent/60"
              />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setCreating(false)}
                className="rounded-lg px-3 py-1.5 text-sm text-fg-muted hover:bg-fg/10"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!newTitle.trim() || !newFolder}
                className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
              >
                Create
              </button>
            </div>
          </form>
        </Modal>
      )}

      {confirmDelete && doc && (
        <ConfirmDialog
          title={`Delete "${doc.title}"?`}
          message={`Permanently deletes ${doc.filename}, its revision history, and its comment threads.`}
          confirmLabel="Delete"
          onCancel={() => setConfirmDelete(false)}
          onConfirm={async () => {
            setConfirmDelete(false);
            try {
              await api.deleteDoc(doc.id);
              setDoc(null);
              setActiveId(null);
              void loadList();
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        />
      )}
    </div>
  );
}
