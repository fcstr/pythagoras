import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Streamdown } from "streamdown";
import {
  LuArrowLeft,
  LuBookOpen,
  LuCode,
  LuDownload,
  LuEye,
  LuEyeOff,
  LuFile,
  LuFilePlus,
  LuFolder,
  LuFolderOpen,
  LuFolderPlus,
  LuImage,
  LuLink2,
  LuPencil,
  LuPin,
  LuRadio,
  LuRefreshCw,
  LuSave,
  LuTrash2,
  LuTriangleAlert,
  LuUndo2,
  LuUpload,
  LuX,
} from "react-icons/lu";
import {
  ApiError,
  api,
  type PortalEvent,
  type UnsavedGitWork,
  type WorkspaceEntry,
  type WorkspaceFileRead,
} from "../api";
import { ConfirmDialog, Modal } from "./Modal";

const DOTFILES_KEY = "pythagoras.files.showDotfiles";
const MD_PREVIEW_KEY = "pythagoras.files.mdPreview";

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

function isMarkdownPath(p: string): boolean {
  return /\.(md|markdown|mdx)$/i.test(p);
}

function joinPath(dir: string, name: string): string {
  return dir ? `${dir}/${name}` : name;
}

function draftKey(sessionId: string): string {
  return `pythagoras.files.draft.${sessionId}`;
}

interface SavedDraft {
  path: string;
  content: string;
  baseMtime: number;
}

function loadDraft(sessionId: string): SavedDraft | null {
  try {
    const raw = sessionStorage.getItem(draftKey(sessionId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SavedDraft;
    if (parsed && typeof parsed.path === "string" && typeof parsed.content === "string") {
      return parsed;
    }
  } catch {}
  return null;
}

function saveDraft(sessionId: string, draft: SavedDraft | null): void {
  try {
    if (!draft) sessionStorage.removeItem(draftKey(sessionId));
    else sessionStorage.setItem(draftKey(sessionId), JSON.stringify(draft));
  } catch {}
}

/** Extract the latest workspace-relative file path touched by the agent's read/write/edit tools. */
function latestAgentFile(events: PortalEvent[], workspace: string): { path: string; seq: number } | null {
  const normWs = workspace.replace(/\\/g, "/").replace(/\/+$/, "");
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev.type !== "tool_execution_start" && ev.type !== "tool_execution_end") continue;
    const p = (ev.payload ?? {}) as Record<string, any>;
    const name = String(p.toolName ?? p.name ?? "").toLowerCase();
    if (!["read", "write", "edit"].includes(name)) continue;
    const args = p.args ?? p.input ?? p.parameters ?? {};
    const rawPath = typeof args.path === "string" ? args.path : typeof args.file_path === "string" ? args.file_path : "";
    if (!rawPath) continue;
    const clean = rawPath.replace(/\\/g, "/").trim();
    if (clean.startsWith("/")) {
      if (clean.startsWith(normWs + "/")) {
        return { path: clean.slice(normWs.length + 1), seq: ev.seq };
      }
      continue;
    }
    const stripped = clean.replace(/^\.\//, "").replace(/^\/+/, "");
    if (stripped && !stripped.startsWith("..")) {
      return { path: stripped, seq: ev.seq };
    }
  }
  return null;
}

async function readDroppedEntries(dt: DataTransfer): Promise<{ files: { relPath: string; file: File }[]; emptyDirs: string[] }> {
  const files: { relPath: string; file: File }[] = [];
  const emptyDirs: string[] = [];

  const walkEntry = async (entry: any, prefix: string): Promise<void> => {
    if (entry.isFile) {
      const file: File = await new Promise((resolve, reject) => entry.file(resolve, reject));
      files.push({ relPath: prefix ? `${prefix}/${entry.name}` : entry.name, file });
    } else if (entry.isDirectory) {
      const dirRel = prefix ? `${prefix}/${entry.name}` : entry.name;
      const reader = entry.createReader();
      const children: any[] = [];
      // readEntries returns batches until empty array
      while (true) {
        const batch: any[] = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        children.push(...batch);
      }
      if (!children.length) {
        emptyDirs.push(dirRel);
      } else {
        for (const child of children) {
          await walkEntry(child, dirRel);
        }
      }
    }
  };

  const items = Array.from(dt.items || []);
  const entries = items
    .map((it) => (typeof (it as any).webkitGetAsEntry === "function" ? (it as any).webkitGetAsEntry() : null))
    .filter(Boolean);

  if (entries.length > 0) {
    for (const entry of entries) {
      await walkEntry(entry, "");
    }
    return { files, emptyDirs };
  }

  for (const file of Array.from(dt.files || [])) {
    const rel = (file as any).webkitRelativePath || file.name;
    files.push({ relPath: rel, file });
  }
  return { files, emptyDirs };
}

export function FilesPanel({
  sessionId,
  workspace,
  events,
  requestedFile,
  onClose,
}: {
  sessionId: string;
  workspace: string;
  events: PortalEvent[];
  requestedFile?: { path: string; seq: number } | null;
  onClose: () => void;
}) {
  const [dirPath, setDirPath] = useState("");
  const [rootReal, setRootReal] = useState(workspace);
  const [entries, setEntries] = useState<WorkspaceEntry[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loadingDir, setLoadingDir] = useState(true);

  const [showDotfiles, setShowDotfiles] = useState(
    () => localStorage.getItem(DOTFILES_KEY) === "true",
  );
  const [showFullPath, setShowFullPath] = useState(false);
  const [followAgent, setFollowAgent] = useState(true);
  const [mdPreview, setMdPreview] = useState(
    () => localStorage.getItem(MD_PREVIEW_KEY) !== "false",
  );

  // Open file state
  const [openFile, setOpenFile] = useState<WorkspaceFileRead | null>(null);
  const [editorText, setEditorText] = useState("");
  const [baseMtime, setBaseMtime] = useState<number>(0);
  const [dirty, setDirty] = useState(false);
  const [conflictMtime, setConflictMtime] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);

  // Inline create / rename / delete / upload states
  const [creatingKind, setCreatingKind] = useState<"file" | "folder" | null>(null);
  const [createName, setCreateName] = useState("");
  const [renamingName, setRenamingName] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");

  const [deleteTarget, setDeleteTarget] = useState<{
    entry: WorkspaceEntry;
    fullRel: string;
    unsaved: UnsavedGitWork | null;
    checking: boolean;
  } | null>(null);

  const [dragActive, setDragActive] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);
  const [uploadErrors, setUploadErrors] = useState<{ path: string; error: string }[]>([]);
  const [error, setError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const lastFollowedSeqRef = useRef<number>(0);
  const openFileRef = useRef<WorkspaceFileRead | null>(null);
  openFileRef.current = openFile;
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;

  const loadDirectory = useCallback(
    async (path: string) => {
      setLoadingDir(true);
      setError(null);
      try {
        const res = await api.filesList(sessionId, path);
        setDirPath(res.path);
        setRootReal(res.root);
        setEntries(res.entries);
        setTruncated(res.truncated);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setLoadingDir(false);
      }
    },
    [sessionId],
  );

  const openFilePath = useCallback(
    async (path: string, opts?: { fromAgent?: boolean; preserveDraft?: boolean }) => {
      setLoadingFile(true);
      setError(null);
      setConflictMtime(null);
      try {
        const res = await api.fileRead(sessionId, path);
        const parentDir = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
        setDirPath(parentDir);
        setOpenFile(res);
        setBaseMtime(res.mtime);

        const saved = opts?.preserveDraft ? loadDraft(sessionId) : null;
        if (saved && saved.path === res.path && !res.binary) {
          setEditorText(saved.content);
          setDirty(saved.content !== (res.content ?? ""));
          if (Math.abs(saved.baseMtime - res.mtime) > 2) {
            setConflictMtime(res.mtime);
          }
        } else {
          setEditorText(res.content ?? "");
          setDirty(false);
          if (!opts?.fromAgent) saveDraft(sessionId, null);
        }
        // Empty new markdown file opens in Source so you can start typing immediately.
        if (isMarkdownPath(res.path) && !(res.content ?? "").trim()) {
          setMdPreview(false);
        }
      } catch (e) {
        if (!opts?.fromAgent) setError(e instanceof Error ? e.message : String(e));
      } finally {
        setLoadingFile(false);
      }
    },
    [sessionId],
  );

  // Initial load & restore unsaved draft for this chat
  useEffect(() => {
    setOpenFile(null);
    setDirty(false);
    setConflictMtime(null);
    setError(null);
    lastFollowedSeqRef.current = 0;

    const draft = loadDraft(sessionId);
    if (draft) {
      void openFilePath(draft.path, { preserveDraft: true });
    } else {
      void loadDirectory("");
    }
  }, [sessionId, loadDirectory, openFilePath]);

  // Handle cross-panel jump from GitPanel ("Open in Files")
  useEffect(() => {
    if (!requestedFile) return;
    if (dirtyRef.current && openFileRef.current?.path !== requestedFile.path) {
      setError(`Save or discard unsaved changes in "${openFileRef.current?.path}" before opening another file.`);
      return;
    }
    setFollowAgent(false);
    void openFilePath(requestedFile.path);
  }, [requestedFile, openFilePath]);

  // Follow agent tool calls (`read`, `write`, `edit`)
  const agentTouch = useMemo(() => latestAgentFile(events, workspace), [events, workspace]);
  useEffect(() => {
    if (!agentTouch || agentTouch.seq === lastFollowedSeqRef.current) return;
    lastFollowedSeqRef.current = agentTouch.seq;

    const cur = openFileRef.current;
    if (cur && cur.path === agentTouch.path) {
      // Currently viewing this file: live-reload (or mark conflict if dirty)
      api
        .fileRead(sessionId, cur.path)
        .then((fresh) => {
          if (Math.abs(fresh.mtime - baseMtime) <= 2) return;
          if (dirtyRef.current) {
            setConflictMtime(fresh.mtime);
          } else {
            setOpenFile(fresh);
            setBaseMtime(fresh.mtime);
            setEditorText(fresh.content ?? "");
          }
        })
        .catch(() => {});
      return;
    }

    if (followAgent && !dirtyRef.current) {
      void openFilePath(agentTouch.path, { fromAgent: true });
    }
  }, [agentTouch, followAgent, sessionId, baseMtime, openFilePath]);

  // Live poll open file every 4s while tab is visible
  useEffect(() => {
    if (!openFile || openFile.binary) return;
    const t = setInterval(() => {
      if (document.visibilityState !== "visible") return;
      api
        .fileRead(sessionId, openFile.path)
        .then((fresh) => {
          if (Math.abs(fresh.mtime - baseMtime) <= 2) return;
          if (dirtyRef.current) {
            setConflictMtime(fresh.mtime);
          } else {
            setOpenFile(fresh);
            setBaseMtime(fresh.mtime);
            setEditorText(fresh.content ?? "");
          }
        })
        .catch(() => {});
    }, 4000);
    return () => clearInterval(t);
  }, [openFile, sessionId, baseMtime]);

  const handleSave = useCallback(
    async (force = false) => {
      if (!openFile || openFile.binary || saving) return;
      setSaving(true);
      setError(null);
      try {
        const res = await api.fileWrite(sessionId, openFile.path, editorText, {
          mtime: force ? undefined : baseMtime,
        });
        setBaseMtime(res.mtime);
        setOpenFile((prev) =>
          prev ? { ...prev, size: res.size, mtime: res.mtime, content: editorText } : prev,
        );
        setDirty(false);
        setConflictMtime(null);
        saveDraft(sessionId, null);
      } catch (e) {
        if (e instanceof ApiError && e.code === "conflict") {
          setConflictMtime(typeof e.data.mtime === "number" ? e.data.mtime : Date.now());
        } else {
          setError(e instanceof Error ? e.message : String(e));
        }
      } finally {
        setSaving(false);
      }
    },
    [openFile, saving, sessionId, editorText, baseMtime],
  );

  // Ctrl/Cmd+S keyboard shortcut while editing
  useEffect(() => {
    if (!openFile || openFile.binary) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirtyRef.current) void handleSave(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openFile, handleSave]);

  const handleCreate = async () => {
    const name = createName.trim();
    if (!name || !creatingKind) return;
    setError(null);
    try {
      if (creatingKind === "folder") {
        await api.folderCreate(sessionId, dirPath, name);
        setCreatingKind(null);
        setCreateName("");
        await loadDirectory(dirPath);
      } else {
        const rel = joinPath(dirPath, name);
        await api.fileWrite(sessionId, rel, "", { create: true });
        setCreatingKind(null);
        setCreateName("");
        setFollowAgent(false);
        await openFilePath(rel);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleRename = async (entry: WorkspaceEntry) => {
    const nextName = renameValue.trim();
    setRenamingName(null);
    if (!nextName || nextName === entry.name) return;
    setError(null);
    try {
      await api.fileRename(sessionId, joinPath(dirPath, entry.name), nextName);
      await loadDirectory(dirPath);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const beginDelete = async (entry: WorkspaceEntry) => {
    const fullRel = joinPath(dirPath, entry.name);
    if (entry.type === "dir" && !entry.link) {
      setDeleteTarget({ entry, fullRel, unsaved: null, checking: true });
      try {
        const res = await api.fileUnsaved(sessionId, fullRel);
        setDeleteTarget({ entry, fullRel, unsaved: res.unsaved, checking: false });
      } catch {
        setDeleteTarget({ entry, fullRel, unsaved: null, checking: false });
      }
    } else {
      setDeleteTarget({ entry, fullRel, unsaved: null, checking: false });
    }
  };

  const confirmDelete = async (discard: boolean) => {
    if (!deleteTarget) return;
    setError(null);
    try {
      await api.fileDelete(sessionId, deleteTarget.fullRel, discard);
      setDeleteTarget(null);
      await loadDirectory(dirPath);
    } catch (e) {
      if (e instanceof ApiError && e.code === "unsaved-work") {
        setDeleteTarget((prev) =>
          prev ? { ...prev, unsaved: (e.data.unsaved as UnsavedGitWork) ?? null, checking: false } : null,
        );
      } else {
        setError(e instanceof Error ? e.message : String(e));
        setDeleteTarget(null);
      }
    }
  };

  const uploadBatch = async (
    items: { relPath: string; file: File }[],
    emptyDirs: string[] = [],
  ) => {
    if (!items.length && !emptyDirs.length) return;
    setUploadErrors([]);
    setError(null);
    const errs: { path: string; error: string }[] = [];
    try {
      if (emptyDirs.length > 0) {
        setUploadStatus(`Creating ${emptyDirs.length} folder(s)…`);
        const res = await api.fileUploadEmptyDirs(sessionId, dirPath, emptyDirs);
        errs.push(...res.errors);
      }
      for (let i = 0; i < items.length; i++) {
        const { relPath, file } = items[i];
        setUploadStatus(`Uploading ${i + 1}/${items.length}: ${relPath}`);
        try {
          const res = await api.fileUploadRaw(sessionId, dirPath, relPath, file);
          errs.push(...res.errors);
        } catch (e) {
          errs.push({ path: relPath, error: e instanceof Error ? e.message : String(e) });
        }
      }
    } finally {
      setUploadStatus(null);
      setUploadErrors(errs);
      await loadDirectory(dirPath);
    }
  };

  const { visibleEntries, hiddenDotfiles } = useMemo(() => {
    if (showDotfiles) return { visibleEntries: entries, hiddenDotfiles: 0 };
    let hidden = 0;
    const vis = entries.filter((e) => {
      if (e.name.startsWith(".")) {
        hidden++;
        return false;
      }
      return true;
    });
    return { visibleEntries: vis, hiddenDotfiles: hidden };
  }, [entries, showDotfiles]);

  const breadcrumbs = useMemo(() => {
    if (!dirPath) return [];
    const segs = dirPath.split("/");
    return segs.map((label, idx) => ({
      label,
      path: segs.slice(0, idx + 1).join("/"),
    }));
  }, [dirPath]);

  const isMd = openFile ? isMarkdownPath(openFile.path) : false;

  return (
    <div
      className={`flex min-h-0 flex-1 flex-col bg-canvas ${
        dragActive ? "ring-2 ring-inset ring-accent" : ""
      }`}
      onDragOver={(e) => {
        if (openFile) return;
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragActive(false);
      }}
      onDrop={(e) => {
        if (openFile) return;
        e.preventDefault();
        setDragActive(false);
        void readDroppedEntries(e.dataTransfer).then(({ files, emptyDirs }) =>
          uploadBatch(files, emptyDirs),
        );
      }}
    >
      {/* Hidden upload inputs */}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files || []).map((file) => ({
            relPath: file.name,
            file,
          }));
          e.target.value = "";
          void uploadBatch(files);
        }}
      />
      <input
        ref={folderInputRef}
        type="file"
        multiple
        // @ts-expect-error webkitdirectory is supported in Chromium/Firefox/Safari
        webkitdirectory=""
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files || []).map((file) => ({
            relPath: (file as any).webkitRelativePath || file.name,
            file,
          }));
          e.target.value = "";
          void uploadBatch(files);
        }}
      />

      {/* Panel Header */}
      <div className="flex items-center gap-1 border-b border-line bg-surface px-2.5 py-1.5">
        <LuFolderOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
        <span className="text-[11px] font-medium text-fg">Files</span>

        <button
          type="button"
          onClick={() => setFollowAgent((v) => !v)}
          title={followAgent ? "Following files the agent reads/edits" : "Click to follow agent file activity"}
          className={`ml-1 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] transition ${
            followAgent
              ? "bg-accent/15 text-accent"
              : "bg-fg/5 text-fg-faint hover:text-fg-muted"
          }`}
        >
          <LuRadio className="h-2.5 w-2.5" />
          {followAgent ? "Following" : "Follow"}
        </button>

        <div className="ml-auto flex items-center gap-0.5">
          <button
            type="button"
            onClick={() => setShowFullPath((v) => !v)}
            title={showFullPath ? "Hide full path" : "Show full path"}
            className={`rounded p-1 transition ${
              showFullPath ? "bg-accent/15 text-accent" : "text-fg-faint hover:bg-fg/10 hover:text-fg"
            }`}
          >
            <LuPin className="h-3.5 w-3.5" />
          </button>

          {!openFile && (
            <>
              <button
                type="button"
                onClick={() => {
                  const next = !showDotfiles;
                  setShowDotfiles(next);
                  localStorage.setItem(DOTFILES_KEY, String(next));
                }}
                title={showDotfiles ? "Hide dotfiles" : "Show dotfiles"}
                className={`rounded p-1 transition ${
                  showDotfiles ? "bg-accent/15 text-accent" : "text-fg-faint hover:bg-fg/10 hover:text-fg"
                }`}
              >
                {showDotfiles ? <LuEye className="h-3.5 w-3.5" /> : <LuEyeOff className="h-3.5 w-3.5" />}
              </button>
              <button
                type="button"
                onClick={() => {
                  setCreatingKind("file");
                  setCreateName("");
                }}
                title="New file"
                className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
              >
                <LuFilePlus className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => {
                  setCreatingKind("folder");
                  setCreateName("");
                }}
                title="New folder"
                className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
              >
                <LuFolderPlus className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Upload files"
                className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
              >
                <LuUpload className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => folderInputRef.current?.click()}
                title="Upload folder"
                className="rounded px-1 py-0.5 text-[10px] font-medium text-fg-faint transition hover:bg-fg/10 hover:text-fg"
              >
                +Dir
              </button>
              <a
                href={api.folderArchiveUrl(sessionId, dirPath)}
                title="Download current folder as .tar.gz"
                className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
              >
                <LuDownload className="h-3.5 w-3.5" />
              </a>
            </>
          )}

          <button
            type="button"
            onClick={() => {
              if (openFile) void openFilePath(openFile.path, { preserveDraft: dirty });
              else void loadDirectory(dirPath);
            }}
            title="Refresh"
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
          >
            <LuRefreshCw className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={onClose}
            title="Close Files panel"
            aria-label="Close Files panel"
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
          >
            <LuX className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Full path strip */}
      {showFullPath && (
        <div className="truncate border-b border-line bg-surface/40 px-2.5 py-1 font-mono text-[10px] text-fg-faint" title={rootReal}>
          {openFile ? `${rootReal}/${openFile.path}` : dirPath ? `${rootReal}/${dirPath}` : rootReal}
        </div>
      )}

      {/* Upload progress & errors */}
      {uploadStatus && (
        <div className="border-b border-line bg-accent/10 px-2.5 py-1 text-[11px] text-accent">
          {uploadStatus}
        </div>
      )}
      {uploadErrors.length > 0 && (
        <div className="space-y-0.5 border-b border-line bg-danger/10 px-2.5 py-1.5 text-[11px] text-danger">
          <div className="flex items-center justify-between font-medium">
            <span>{uploadErrors.length} upload issue(s):</span>
            <button type="button" onClick={() => setUploadErrors([])} className="text-[10px] opacity-80 hover:opacity-100">
              Dismiss
            </button>
          </div>
          {uploadErrors.slice(0, 5).map((ue, idx) => (
            <div key={idx} className="truncate font-mono text-[10px]">
              {ue.path}: {ue.error}
            </div>
          ))}
          {uploadErrors.length > 5 && (
            <div className="text-[10px]">…and {uploadErrors.length - 5} more</div>
          )}
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between border-b border-line bg-danger/10 px-2.5 py-1.5 text-[11px] text-danger">
          <span className="min-w-0 break-words">{error}</span>
          <button type="button" onClick={() => setError(null)} className="ml-2 shrink-0 opacity-75 hover:opacity-100">
            ✕
          </button>
        </div>
      )}

      {/* File Viewer / Editor Mode */}
      {openFile ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface/60 px-2.5 py-1.5">
            <button
              type="button"
              onClick={() => {
                setOpenFile(null);
                setConflictMtime(null);
                void loadDirectory(dirPath);
              }}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              <LuArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
            <span className="min-w-0 flex-1 truncate font-mono text-[11px] font-medium text-fg" title={openFile.path}>
              {openFile.path}
            </span>
            {dirty && (
              <span className="rounded-full bg-warn/15 px-1.5 py-0.5 text-[10px] font-medium text-warn">
                Unsaved
              </span>
            )}
            {isMd && !openFile.binary && (
              <button
                type="button"
                onClick={() => {
                  const next = !mdPreview;
                  setMdPreview(next);
                  localStorage.setItem(MD_PREVIEW_KEY, String(next));
                }}
                title={mdPreview ? "Edit Markdown source" : "Preview rendered Markdown"}
                className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
              >
                {mdPreview ? <LuCode className="h-3 w-3" /> : <LuBookOpen className="h-3 w-3" />}
                {mdPreview ? "Source" : "Preview"}
              </button>
            )}
            <a
              href={api.fileRawUrl(sessionId, openFile.path, true)}
              title="Download file"
              className="rounded-md border border-line p-1 text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              <LuDownload className="h-3 w-3" />
            </a>
            {!openFile.binary && dirty && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setEditorText(openFile.content ?? "");
                    setDirty(false);
                    setConflictMtime(null);
                    saveDraft(sessionId, null);
                  }}
                  title="Discard unsaved changes"
                  className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
                >
                  <LuUndo2 className="h-3 w-3" />
                  Discard
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handleSave(false)}
                  className="inline-flex items-center gap-1 rounded-md bg-accent px-2.5 py-0.5 text-[11px] font-medium text-canvas hover:opacity-90 disabled:opacity-50"
                >
                  <LuSave className="h-3 w-3" />
                  {saving ? "Saving…" : "Save"}
                </button>
              </>
            )}
          </div>

          {conflictMtime !== null && (
            <div className="flex flex-wrap items-center gap-2 border-b border-line bg-warn/15 px-3 py-2 text-xs text-warn">
              <LuTriangleAlert className="h-4 w-4 shrink-0" />
              <span className="flex-1">This file changed on disk since you opened it.</span>
              <button
                type="button"
                onClick={() => {
                  saveDraft(sessionId, null);
                  void openFilePath(openFile.path);
                }}
                className="rounded-md border border-warn/40 bg-canvas px-2 py-0.5 text-[11px] text-fg hover:bg-fg/10"
              >
                Load latest
              </button>
              <button
                type="button"
                onClick={() => void handleSave(true)}
                className="rounded-md bg-warn px-2 py-0.5 text-[11px] font-medium text-canvas hover:opacity-90"
              >
                Save mine anyway
              </button>
            </div>
          )}

          {loadingFile ? (
            <div className="flex flex-1 items-center justify-center text-xs text-fg-faint">
              Loading file…
            </div>
          ) : openFile.image && (openFile.binary || mdPreview) ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 overflow-auto p-4">
              <img
                src={api.fileRawUrl(sessionId, openFile.path, false)}
                alt={openFile.path}
                className="max-h-full max-w-full rounded-lg border border-line object-contain"
              />
              <span className="text-[11px] text-fg-faint">{formatBytes(openFile.size)}</span>
            </div>
          ) : openFile.binary ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
              <LuImage className="h-8 w-8 text-fg-faint" />
              <p className="text-xs text-fg-muted">
                {openFile.tooLarge
                  ? `File is ${formatBytes(openFile.size)} (over the 1 MB editor limit).`
                  : `Binary file (${formatBytes(openFile.size)}) cannot be edited as text.`}
              </p>
              <a
                href={api.fileRawUrl(sessionId, openFile.path, true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-canvas hover:opacity-90"
              >
                <LuDownload className="h-3.5 w-3.5" />
                Download file
              </a>
            </div>
          ) : isMd && mdPreview ? (
            <div className="md flex-1 overflow-y-auto px-4 py-3 text-sm text-fg">
              <Streamdown shikiTheme={["github-light", "github-dark"]}>
                {editorText}
              </Streamdown>
            </div>
          ) : (
            <textarea
              value={editorText}
              onChange={(e) => {
                const next = e.target.value;
                setEditorText(next);
                const isDirty = next !== (openFile.content ?? "");
                setDirty(isDirty);
                saveDraft(
                  sessionId,
                  isDirty ? { path: openFile.path, content: next, baseMtime } : null,
                );
              }}
              spellCheck={false}
              className="min-h-0 flex-1 resize-none bg-canvas p-3 font-mono text-xs leading-relaxed text-fg outline-none"
            />
          )}
        </div>
      ) : (
        /* Directory Browser Mode */
        <div className="flex min-h-0 flex-1 flex-col">
          {/* Breadcrumbs */}
          <div className="flex flex-wrap items-center gap-1 border-b border-line/70 bg-surface/30 px-2.5 py-1.5 text-[11px]">
            <button
              type="button"
              onClick={() => void loadDirectory("")}
              className={`rounded px-1 py-0.5 transition ${
                !dirPath ? "font-medium text-fg" : "text-fg-subtle hover:bg-fg/10 hover:text-fg"
              }`}
            >
              workspace
            </button>
            {breadcrumbs.map((bc) => (
              <span key={bc.path} className="inline-flex items-center gap-1">
                <span className="text-fg-faint">/</span>
                <button
                  type="button"
                  onClick={() => void loadDirectory(bc.path)}
                  className={`rounded px-1 py-0.5 transition ${
                    bc.path === dirPath
                      ? "font-medium text-fg"
                      : "text-fg-subtle hover:bg-fg/10 hover:text-fg"
                  }`}
                >
                  {bc.label}
                </button>
              </span>
            ))}
          </div>

          {/* Inline Create File/Folder bar */}
          {creatingKind && (
            <div className="flex items-center gap-1.5 border-b border-line bg-surface/70 px-2.5 py-2">
              <input
                autoFocus
                value={createName}
                onChange={(e) => setCreateName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void handleCreate();
                  } else if (e.key === "Escape") {
                    setCreatingKind(null);
                    setCreateName("");
                  }
                }}
                placeholder={creatingKind === "folder" ? "New folder name…" : "New file name…"}
                className="min-w-0 flex-1 rounded-lg border border-line bg-canvas px-2 py-1 text-xs text-fg outline-none focus:border-accent"
              />
              <button
                type="button"
                disabled={!createName.trim()}
                onClick={() => void handleCreate()}
                className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas disabled:opacity-40"
              >
                Create
              </button>
              <button
                type="button"
                onClick={() => {
                  setCreatingKind(null);
                  setCreateName("");
                }}
                className="rounded-lg px-2 py-1 text-xs text-fg-subtle hover:bg-fg/10"
              >
                Cancel
              </button>
            </div>
          )}

          {/* File list */}
          <div className="min-h-0 flex-1 overflow-y-auto px-1.5 py-1">
            {loadingDir ? (
              <div className="py-8 text-center text-xs text-fg-faint">Loading…</div>
            ) : visibleEntries.length === 0 ? (
              <div className="py-10 text-center text-xs text-fg-faint">
                Empty folder — drop files or folders here to upload.
              </div>
            ) : (
              <ul className="space-y-0.5">
                {visibleEntries.map((entry) => {
                  const fullRel = joinPath(dirPath, entry.name);
                  const isRenaming = renamingName === entry.name;
                  const disabledLink = entry.type === "link";
                  return (
                    <li
                      key={entry.name}
                      className="group flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs transition hover:bg-fg/5"
                    >
                      {entry.type === "dir" ? (
                        <LuFolder className="h-3.5 w-3.5 shrink-0 text-accent" />
                      ) : entry.type === "link" ? (
                        <LuLink2 className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                      ) : (
                        <LuFile className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                      )}

                      {isRenaming ? (
                        <input
                          autoFocus
                          value={renameValue}
                          onChange={(e) => setRenameValue(e.target.value)}
                          onBlur={() => void handleRename(entry)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void handleRename(entry);
                            } else if (e.key === "Escape") {
                              setRenamingName(null);
                            }
                          }}
                          className="min-w-0 flex-1 rounded border border-accent bg-canvas px-1.5 py-0.5 text-xs text-fg outline-none"
                        />
                      ) : (
                        <button
                          type="button"
                          disabled={disabledLink}
                          onClick={() => {
                            if (entry.type === "dir") {
                              void loadDirectory(fullRel);
                            } else if (entry.type === "file") {
                              setFollowAgent(false);
                              void openFilePath(fullRel);
                            }
                          }}
                          className={`min-w-0 flex-1 truncate text-left ${
                            disabledLink
                              ? "cursor-not-allowed text-fg-faint line-through opacity-60"
                              : "text-fg hover:text-accent"
                          }`}
                          title={
                            disabledLink
                              ? "Symlink points outside the workspace or is broken"
                              : entry.name
                          }
                        >
                          {entry.name}
                          {entry.link && !disabledLink && (
                            <span className="ml-1 text-[10px] text-fg-faint">↗</span>
                          )}
                        </button>
                      )}

                      {entry.type === "file" && (
                        <span className="shrink-0 font-mono text-[10px] text-fg-faint">
                          {formatBytes(entry.size)}
                        </span>
                      )}

                      <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
                        {!disabledLink && (
                          <a
                            href={
                              entry.type === "dir"
                                ? api.folderArchiveUrl(sessionId, fullRel)
                                : api.fileRawUrl(sessionId, fullRel, true)
                            }
                            title={entry.type === "dir" ? "Download as .tar.gz" : "Download file"}
                            className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                          >
                            <LuDownload className="h-3 w-3" />
                          </a>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setRenamingName(entry.name);
                            setRenameValue(entry.name);
                          }}
                          title="Rename"
                          className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                        >
                          <LuPencil className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void beginDelete(entry)}
                          title="Delete"
                          className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                        >
                          <LuTrash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}

            {hiddenDotfiles > 0 && (
              <div className="px-2 py-2 text-[10px] text-fg-faint">
                {hiddenDotfiles} hidden dotfile{hiddenDotfiles === 1 ? "" : "s"} —{" "}
                <button
                  type="button"
                  onClick={() => {
                    setShowDotfiles(true);
                    localStorage.setItem(DOTFILES_KEY, "true");
                  }}
                  className="text-accent hover:underline"
                >
                  show
                </button>
              </div>
            )}
            {truncated && (
              <div className="px-2 py-1 text-[10px] text-warn">
                Showing first 2,000 entries.
              </div>
            )}
          </div>
        </div>
      )}

      {/* Standard delete dialog (no unsaved git work) */}
      {deleteTarget && !deleteTarget.checking && !deleteTarget.unsaved && (
        <ConfirmDialog
          title={`Delete "${deleteTarget.entry.name}"?`}
          message={
            deleteTarget.entry.link
              ? "This removes only the symbolic link; its target is untouched."
              : deleteTarget.entry.type === "dir"
                ? "This deletes the folder and everything inside it."
                : "This permanently deletes the file."
          }
          confirmLabel="Delete"
          onConfirm={() => void confirmDelete(false)}
          onCancel={() => setDeleteTarget(null)}
        />
      )}

      {/* Unsaved Git Work Guard modal */}
      {deleteTarget && (deleteTarget.checking || deleteTarget.unsaved) && (
        <Modal
          title={
            deleteTarget.checking
              ? `Checking "${deleteTarget.entry.name}"…`
              : `Unsaved git work in "${deleteTarget.entry.name}"`
          }
          onClose={() => setDeleteTarget(null)}
          footer={
            !deleteTarget.checking && (
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setDeleteTarget(null)}
                  className="rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg hover:bg-fg/10"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={() => void confirmDelete(true)}
                  className="rounded-lg bg-danger px-3 py-1.5 text-xs font-medium text-canvas hover:opacity-90"
                >
                  Delete anyway
                </button>
              </div>
            )
          }
        >
          {deleteTarget.checking ? (
            <p className="py-4 text-xs text-fg-subtle">
              Inspecting folder for uncommitted changes, unpushed commits, and stashes…
            </p>
          ) : (
            <div className="space-y-2 text-xs text-fg-muted">
              <div className="flex items-start gap-2 rounded-xl bg-warn/10 p-3 text-warn">
                <LuTriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
                <div>
                  Deleting this folder will permanently lose git work that is not backed up on a remote:
                  <ul className="mt-1.5 list-disc pl-4">
                    {deleteTarget.unsaved!.changed > 0 && (
                      <li>{deleteTarget.unsaved!.changed} uncommitted change(s)</li>
                    )}
                    {deleteTarget.unsaved!.unpushed > 0 && (
                      <li>{deleteTarget.unsaved!.unpushed} unpushed commit(s)</li>
                    )}
                    {deleteTarget.unsaved!.stashes > 0 && (
                      <li>{deleteTarget.unsaved!.stashes} stash(es)</li>
                    )}
                  </ul>
                </div>
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
