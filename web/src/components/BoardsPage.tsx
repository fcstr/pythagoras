import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  LuArchive,
  LuEllipsis,
  LuFolder,
  LuKanban,
  LuPencil,
  LuPlus,
  LuTrash2,
} from "react-icons/lu";
import { api, type KanbanBoard, type KanbanBoardSummary } from "../api";
import type { PlaceAgent, Places } from "../session-folders";
import { KanbanBoardView } from "./KanbanBoardView";
import { ConfirmDialog, Modal } from "./Modal";

const LAST_BOARD_KEY = "pythagoras.kanban.lastBoard";

export function BoardsPage({
  places,
  onOpenSession,
}: {
  places: Places | null | undefined;
  onOpenSession: (sessionId: string) => void;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const urlBoardId = searchParams.get("board");

  const [boards, setBoards] = useState<KanbanBoardSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [activeBoard, setActiveBoard] = useState<KanbanBoard | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [menuOpen, setMenuOpen] = useState(false);
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const activeBoardRef = useRef<KanbanBoard | null>(null);
  activeBoardRef.current = activeBoard;

  const agents: readonly PlaceAgent[] = places?.agents ?? [];
  const projects = places?.projects ?? [];

  const selectBoardId = useCallback(
    (id: string | null) => {
      if (id) {
        localStorage.setItem(LAST_BOARD_KEY, id);
        setSearchParams({ board: id }, { replace: true });
      } else {
        localStorage.removeItem(LAST_BOARD_KEY);
        setSearchParams({}, { replace: true });
      }
    },
    [setSearchParams],
  );

  const loadBoard = useCallback(async (id: string, checkVersion = false) => {
    try {
      const current = activeBoardRef.current;
      const ver = checkVersion && current?.id === id ? current.version : undefined;
      const res = await api.kanbanBoard(id, ver);
      if (res.board) setActiveBoard(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const refreshAll = useCallback(
    async (preferredId?: string | null) => {
      try {
        const list = await api.kanbanBoards();
        setBoards(list.boards);
        setLoadingList(false);

        const wanted =
          preferredId ??
          urlBoardId ??
          localStorage.getItem(LAST_BOARD_KEY) ??
          list.boards[0]?.id ??
          null;
        const matched =
          list.boards.find((b) => b.id === wanted) ?? list.boards[0] ?? null;

        if (!matched) {
          setActiveBoard(null);
          return;
        }
        if (matched.id !== urlBoardId) {
          selectBoardId(matched.id);
        } else {
          localStorage.setItem(LAST_BOARD_KEY, matched.id);
        }
        await loadBoard(matched.id, true);
      } catch (e) {
        setLoadingList(false);
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [urlBoardId, selectBoardId, loadBoard],
  );

  // Initial load & react to URL ?board= changes
  useEffect(() => {
    void refreshAll(urlBoardId);
  }, [urlBoardId, refreshAll]);

  // Live SSE stream for instant updates across tabs, orchestrator, and subagents
  useEffect(() => {
    let closed = false;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      if (closed) return;
      es = new EventSource("/api/kanban/events");
      es.addEventListener("kanban", () => {
        void refreshAll(activeBoardRef.current?.id ?? urlBoardId);
      });
      es.onerror = () => {
        es?.close();
        if (!closed) timer = setTimeout(connect, 3000);
      };
    };
    connect();

    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void refreshAll(activeBoardRef.current?.id ?? urlBoardId);
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      es?.close();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refreshAll, urlBoardId]);

  // Close actions menu on outside click
  useEffect(() => {
    if (!menuOpen) return;
    const onDoc = () => setMenuOpen(false);
    document.addEventListener("click", onDoc);
    return () => document.removeEventListener("click", onDoc);
  }, [menuOpen]);

  const handleBoardMutated = (next: KanbanBoard) => {
    setActiveBoard(next);
    setBoards((prev) =>
      prev.map((b) =>
        b.id === next.id
          ? {
              ...b,
              name: next.name,
              description: next.description,
              workspace: next.workspace,
              version: next.version,
              updated: next.updated,
              archived: next.cards.filter((c) => c.archived).length,
              columns: next.columns.map((c) => ({
                id: c.id,
                name: c.name,
                cards: next.cards.filter((card) => !card.archived && card.column === c.id).length,
              })),
            }
          : b,
      ),
    );
  };

  const handleDeleteBoard = async () => {
    if (!activeBoard) return;
    setConfirmDelete(false);
    try {
      await api.kanbanDeleteBoard(activeBoard.id);
      setActiveBoard(null);
      const list = await api.kanbanBoards();
      setBoards(list.boards);
      const next = list.boards[0] ?? null;
      selectBoardId(next?.id ?? null);
      if (next) await loadBoard(next.id, false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const archivedCount = activeBoard
    ? activeBoard.cards.filter((c) => c.archived).length
    : 0;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Page header */}
      <header className="flex flex-wrap items-center gap-3 border-b border-line bg-surface/60 px-4 py-3">
        <div className="flex items-center gap-2">
          <LuKanban className="h-4 w-4 text-accent" />
          <h2 className="text-sm font-semibold text-fg">Boards</h2>
        </div>

        {boards.length > 0 && (
          <select
            aria-label="Select kanban board"
            value={activeBoard?.id ?? ""}
            onChange={(e) => {
              const id = e.target.value;
              selectBoardId(id);
              void loadBoard(id, false);
            }}
            className="max-w-xs rounded-lg border border-line bg-canvas px-2.5 py-1 text-xs font-medium text-fg outline-none focus:border-accent"
          >
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        )}

        {activeBoard?.workspace && (
          <span
            title={`Linked workspace: ${activeBoard.workspace}`}
            className="hidden items-center gap-1 rounded-full border border-line bg-canvas px-2 py-0.5 font-mono text-[10px] text-fg-faint md:inline-flex"
          >
            <LuFolder className="h-3 w-3" />
            {activeBoard.workspace.split("/").filter(Boolean).pop() ?? activeBoard.workspace}
          </span>
        )}

        {activeBoard?.description && (
          <p className="hidden min-w-0 flex-1 truncate text-xs text-fg-subtle lg:block">
            {activeBoard.description}
          </p>
        )}

        <div className="ml-auto flex items-center gap-2">
          {activeBoard && archivedCount > 0 && (
            <button
              type="button"
              onClick={() => setArchivedOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg"
            >
              <LuArchive className="h-3.5 w-3.5" />
              Archived ({archivedCount})
            </button>
          )}

          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas transition hover:opacity-90"
          >
            <LuPlus className="h-3.5 w-3.5" />
            New board
          </button>

          {activeBoard && (
            <div className="relative">
              <button
                type="button"
                aria-label="Board actions"
                onClick={(e) => {
                  e.stopPropagation();
                  setMenuOpen((v) => !v);
                }}
                className="rounded-lg border border-line p-1.5 text-fg-muted transition hover:bg-fg/5 hover:text-fg"
              >
                <LuEllipsis className="h-4 w-4" />
              </button>
              {menuOpen && (
                <div
                  onClick={(e) => e.stopPropagation()}
                  className="absolute right-0 top-full z-30 mt-1 w-44 rounded-xl border border-line bg-surface py-1 text-xs shadow-pop"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      setEditOpen(true);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                  >
                    <LuPencil className="h-3.5 w-3.5" />
                    Edit board details
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      setArchivedOpen(true);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                  >
                    <LuArchive className="h-3.5 w-3.5" />
                    Archived cards ({archivedCount})
                  </button>
                  <div className="my-1 border-t border-line" />
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      setConfirmDelete(true);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-danger/80 hover:bg-danger/10 hover:text-danger"
                  >
                    <LuTrash2 className="h-3.5 w-3.5" />
                    Delete board
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      {error && (
        <div className="flex items-center justify-between bg-danger/10 px-4 py-2 text-xs text-danger">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="opacity-70 hover:opacity-100">
            Dismiss
          </button>
        </div>
      )}

      {/* Main board area */}
      {loadingList ? (
        <div className="flex flex-1 items-center justify-center text-xs text-fg-faint">
          Loading boards…
        </div>
      ) : activeBoard ? (
        <KanbanBoardView
          board={activeBoard}
          agents={agents}
          archivedOpen={archivedOpen}
          onArchivedOpenChange={setArchivedOpen}
          onBoardChange={handleBoardMutated}
          onOpenSession={onOpenSession}
        />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-4 text-center">
          <div className="grid h-12 w-12 place-items-center rounded-2xl bg-surface text-accent">
            <LuKanban className="h-6 w-6" />
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-medium text-fg">No Kanban boards yet</h3>
            <p className="max-w-sm text-xs text-fg-subtle">
              Create a shared board for you, orchestrator chats, and parallel subagents to coordinate tasks live.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-medium text-canvas transition hover:opacity-90"
          >
            <LuPlus className="h-3.5 w-3.5" />
            Create your first board
          </button>
        </div>
      )}

      {createOpen && (
        <BoardFormModal
          title="New kanban board"
          projects={projects}
          onClose={() => setCreateOpen(false)}
          onSubmit={async (values) => {
            const cols = values.columns
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
            const res = await api.kanbanCreateBoard({
              name: values.name,
              description: values.description,
              workspace: values.workspace,
              columns: cols.length > 0 ? cols : undefined,
            });
            setCreateOpen(false);
            setActiveBoard(res.board);
            selectBoardId(res.board.id);
            const list = await api.kanbanBoards();
            setBoards(list.boards);
          }}
        />
      )}

      {editOpen && activeBoard && (
        <BoardFormModal
          title="Edit board details"
          initial={{
            name: activeBoard.name,
            description: activeBoard.description,
            workspace: activeBoard.workspace,
          }}
          projects={projects}
          onClose={() => setEditOpen(false)}
          onSubmit={async (values) => {
            const res = await api.kanbanUpdateBoard(activeBoard.id, {
              name: values.name,
              description: values.description,
              workspace: values.workspace,
            });
            setEditOpen(false);
            handleBoardMutated(res.board);
          }}
        />
      )}

      {confirmDelete && activeBoard && (
        <ConfirmDialog
          title={`Delete board "${activeBoard.name}"?`}
          message={`This permanently deletes the board and all ${activeBoard.cards.length} card${activeBoard.cards.length === 1 ? "" : "s"} on it.`}
          confirmLabel="Delete board"
          onConfirm={() => void handleDeleteBoard()}
          onCancel={() => setConfirmDelete(false)}
        />
      )}
    </div>
  );
}

function BoardFormModal({
  title,
  initial,
  projects,
  onClose,
  onSubmit,
}: {
  title: string;
  initial?: { name: string; description: string; workspace: string };
  projects: readonly { name: string; path: string }[];
  onClose: () => void;
  onSubmit: (values: {
    name: string;
    description: string;
    workspace: string;
    columns: string;
  }) => Promise<void>;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [workspace, setWorkspace] = useState(initial?.workspace ?? "");
  const [columns, setColumns] = useState("To do, In progress, Review, Done");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async () => {
    if (!name.trim() || saving) return;
    setSaving(true);
    setErr(null);
    try {
      await onSubmit({
        name: name.trim(),
        description: description.trim(),
        workspace: workspace.trim(),
        columns,
      });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setSaving(false);
    }
  };

  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg hover:bg-fg/10"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={saving || !name.trim()}
            onClick={() => void submit()}
            className="rounded-lg bg-accent px-3.5 py-1.5 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-40"
          >
            {saving ? "Saving…" : initial ? "Save" : "Create board"}
          </button>
        </div>
      }
    >
      <div className="space-y-3">
        {err && <div className="rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{err}</div>}
        <label className="block space-y-1">
          <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
            Name
          </span>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void submit()}
            placeholder="e.g. Swarm Sprint, Release 0.2…"
            className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs text-fg outline-none focus:border-accent"
          />
        </label>

        <label className="block space-y-1">
          <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
            Description (optional)
          </span>
          <textarea
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What this board tracks…"
            className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs text-fg outline-none focus:border-accent"
          />
        </label>

        <label className="block space-y-1">
          <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
            Project workspace (optional)
          </span>
          <select
            value={workspace}
            onChange={(e) => setWorkspace(e.target.value)}
            className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs text-fg outline-none focus:border-accent"
          >
            <option value="">Global / Agent Home</option>
            {projects.map((p) => (
              <option key={p.path} value={p.path}>
                {p.name} ({p.path})
              </option>
            ))}
          </select>
        </label>

        {!initial && (
          <label className="block space-y-1">
            <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
              Columns (comma-separated)
            </span>
            <input
              value={columns}
              onChange={(e) => setColumns(e.target.value)}
              placeholder="To do, In progress, Done"
              className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs text-fg outline-none focus:border-accent"
            />
          </label>
        )}
      </div>
    </Modal>
  );
}
