import { useCallback, useEffect, useRef, useState } from "react";
import { LuExternalLink, LuKanban, LuPlus, LuX } from "react-icons/lu";
import { api, type KanbanBoard, type KanbanBoardSummary } from "../api";
import type { PlaceAgent } from "../session-folders";
import { KanbanBoardView } from "./KanbanBoardView";

const LAST_BOARD_KEY = "pythagoras.kanban.lastBoard";

export function KanbanPanel({
  sessionId,
  workspace,
  agents = [],
  requestedBoardId,
  refreshSignal = 0,
  onOpenSession,
  onOpenFullBoard,
  onClose,
}: {
  sessionId: string;
  workspace: string;
  agents?: readonly PlaceAgent[];
  /** Explicit board ID to switch to (e.g. clicked from a kanban tool pill in chat). */
  requestedBoardId?: string | null;
  /** Incremented whenever a `kanban_update` SSE event arrives for this chat or its subagents. */
  refreshSignal?: number;
  onOpenSession?: (id: string) => void;
  onOpenFullBoard?: (boardId?: string) => void;
  onClose: () => void;
}) {
  const [boards, setBoards] = useState<KanbanBoardSummary[]>([]);
  const [activeBoard, setActiveBoard] = useState<KanbanBoard | null>(null);
  const [loading, setLoading] = useState(true);
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newBoardName, setNewBoardName] = useState("");
  const [error, setError] = useState<string | null>(null);

  // Until the user manually picks a board, follow whichever board the agent touches.
  const userPinnedRef = useRef(false);
  const activeBoardRef = useRef<KanbanBoard | null>(null);
  activeBoardRef.current = activeBoard;

  // Reset manual pin when switching chats
  useEffect(() => {
    userPinnedRef.current = false;
  }, [sessionId]);

  const loadBoard = useCallback(async (id: string, checkVersion = false) => {
    try {
      const cur = activeBoardRef.current;
      const ver = checkVersion && cur?.id === id ? cur.version : undefined;
      const res = await api.kanbanBoard(id, ver);
      if (res.board) setActiveBoard(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const sync = useCallback(
    async (forceId?: string | null) => {
      try {
        const list = await api.kanbanBoards(sessionId);
        setBoards(list.boards);
        setLoading(false);

        const wanted =
          forceId ??
          (userPinnedRef.current
            ? activeBoardRef.current?.id
            : list.chatBoardId ??
              localStorage.getItem(LAST_BOARD_KEY) ??
              activeBoardRef.current?.id) ??
          list.boards[0]?.id ??
          null;

        const target =
          list.boards.find((b) => b.id === wanted) ?? list.boards[0] ?? null;
        if (!target) {
          setActiveBoard(null);
          return;
        }
        await loadBoard(target.id, true);
      } catch (e) {
        setLoading(false);
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [sessionId, loadBoard],
  );

  // Sync on open, session switch, or explicit kanban_update signal from the chat SSE stream
  useEffect(() => {
    void sync();
  }, [sync, refreshSignal]);

  // Switch immediately if the user clicks a kanban tool pill in the transcript
  useEffect(() => {
    if (!requestedBoardId) return;
    userPinnedRef.current = true;
    void sync(requestedBoardId);
  }, [requestedBoardId, sync]);

  // Also subscribe to global Kanban SSE so edits from other tabs or subagents reflect immediately
  useEffect(() => {
    let closed = false;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const connect = () => {
      if (closed) return;
      es = new EventSource("/api/kanban/events");
      es.addEventListener("kanban", () => {
        void sync();
      });
      es.onerror = () => {
        es?.close();
        if (!closed) timer = setTimeout(connect, 3000);
      };
    };
    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      es?.close();
    };
  }, [sync]);

  const handleCreateQuickBoard = async () => {
    const name = newBoardName.trim();
    if (!name) return;
    setError(null);
    try {
      const res = await api.kanbanCreateBoard({
        name,
        workspace,
        sessionId,
      });
      setNewBoardName("");
      setCreating(false);
      setActiveBoard(res.board);
      localStorage.setItem(LAST_BOARD_KEY, res.board.id);
      const list = await api.kanbanBoards(sessionId);
      setBoards(list.boards);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-canvas">
      {/* Panel header */}
      <div className="flex items-center gap-1.5 border-b border-line bg-surface px-2.5 py-1.5">
        <LuKanban className="h-3.5 w-3.5 shrink-0 text-accent" />
        {boards.length > 0 ? (
          <select
            aria-label="Board in side panel"
            value={activeBoard?.id ?? ""}
            onChange={(e) => {
              const id = e.target.value;
              userPinnedRef.current = true;
              localStorage.setItem(LAST_BOARD_KEY, id);
              void loadBoard(id, false);
            }}
            className="min-w-0 flex-1 truncate rounded-md border border-line bg-canvas px-1.5 py-0.5 text-[11px] font-medium text-fg outline-none focus:border-accent"
          >
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        ) : (
          <span className="flex-1 text-[11px] font-medium text-fg-subtle">Board</span>
        )}

        <button
          type="button"
          onClick={() => setCreating((v) => !v)}
          title="New board"
          className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
        >
          <LuPlus className="h-3.5 w-3.5" />
        </button>

        {onOpenFullBoard && (
          <button
            type="button"
            onClick={() => onOpenFullBoard(activeBoard?.id)}
            title="Open Boards page"
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
          >
            <LuExternalLink className="h-3.5 w-3.5" />
          </button>
        )}

        <button
          type="button"
          onClick={onClose}
          title="Close board panel"
          aria-label="Close board panel"
          className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>

      {creating && (
        <div className="flex items-center gap-1.5 border-b border-line bg-surface/60 px-2.5 py-2">
          <input
            autoFocus
            value={newBoardName}
            onChange={(e) => setNewBoardName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void handleCreateQuickBoard();
              } else if (e.key === "Escape") {
                setCreating(false);
                setNewBoardName("");
              }
            }}
            placeholder="New board name…"
            className="min-w-0 flex-1 rounded-lg border border-line bg-canvas px-2 py-1 text-xs text-fg outline-none focus:border-accent"
          />
          <button
            type="button"
            disabled={!newBoardName.trim()}
            onClick={() => void handleCreateQuickBoard()}
            className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas disabled:opacity-40"
          >
            Create
          </button>
        </div>
      )}

      {error && (
        <div className="bg-danger/10 px-2.5 py-1.5 text-[11px] text-danger">{error}</div>
      )}

      {loading ? (
        <div className="flex flex-1 items-center justify-center text-xs text-fg-faint">
          Loading…
        </div>
      ) : activeBoard ? (
        <KanbanBoardView
          board={activeBoard}
          compact
          agents={agents}
          parentSessionId={sessionId}
          archivedOpen={archivedOpen}
          onArchivedOpenChange={setArchivedOpen}
          onBoardChange={setActiveBoard}
          onOpenSession={onOpenSession}
        />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-4 text-center">
          <p className="text-xs text-fg-subtle">No kanban boards yet.</p>
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-canvas"
          >
            <LuPlus className="h-3.5 w-3.5" />
            Create board
          </button>
        </div>
      )}
    </div>
  );
}
