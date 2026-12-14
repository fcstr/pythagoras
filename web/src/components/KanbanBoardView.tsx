import { useEffect, useMemo, useRef, useState } from "react";
import {
  LuArchive,
  LuArchiveRestore,
  LuArrowDown,
  LuArrowLeft,
  LuArrowRight,
  LuArrowUp,
  LuBot,
  LuCalendar,
  LuEllipsis,
  LuMessageSquare,
  LuPencil,
  LuPlus,
  LuSearch,
  LuTrash2,
  LuUser,
  LuX,
} from "react-icons/lu";
import {
  api,
  type KanbanBoard,
  type KanbanCard,
  type KanbanColumn,
  type KanbanPriority,
} from "../api";
import type { PlaceAgent } from "../session-folders";
import { KanbanCardModal, isCardOverdue } from "./KanbanCardModal";
import { ConfirmDialog, Modal } from "./Modal";

const PRIORITY_STYLE: Record<Exclude<KanbanPriority, "">, string> = {
  urgent: "bg-danger/15 text-danger ring-1 ring-inset ring-danger/30",
  high: "bg-warn/15 text-warn ring-1 ring-inset ring-warn/30",
  medium: "bg-accent/15 text-accent ring-1 ring-inset ring-accent/25",
  low: "bg-fg/10 text-fg-subtle",
};

export function KanbanBoardView({
  board,
  compact = false,
  agents = [],
  parentSessionId,
  archivedOpen = false,
  onArchivedOpenChange,
  onBoardChange,
  onOpenSession,
}: {
  board: KanbanBoard;
  /** Compact stacked/narrow layout for the Chat side panel. */
  compact?: boolean;
  agents?: readonly PlaceAgent[];
  parentSessionId?: string;
  archivedOpen?: boolean;
  onArchivedOpenChange?: (open: boolean) => void;
  onBoardChange: (board: KanbanBoard) => void;
  onOpenSession?: (sessionId: string) => void;
}) {
  const [selectedCardId, setSelectedCardId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filterPriority, setFilterPriority] = useState<string>("");
  const [filterAssignee, setFilterAssignee] = useState<string>("");
  const [filterLabel, setFilterLabel] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  // Drag & drop state
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<{ columnId: string; index: number } | null>(null);

  // Add column inline state
  const [addingCol, setAddingCol] = useState(false);
  const [newColName, setNewColName] = useState("");

  // Column delete confirmation / migration modal
  const [deletingCol, setDeletingCol] = useState<KanbanColumn | null>(null);
  const [moveTargetColId, setMoveTargetColId] = useState<string>("");

  // Close menus on outside click
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  useEffect(() => {
    if (!openMenu) return;
    const onDoc = () => setOpenMenu(null);
    document.addEventListener("click", onDoc);
    return () => document.removeEventListener("click", onDoc);
  }, [openMenu]);

  const activeCards = useMemo(() => board.cards.filter((c) => !c.archived), [board.cards]);
  const archivedCards = useMemo(() => board.cards.filter((c) => c.archived), [board.cards]);

  const allAssignees = useMemo(() => {
    const s = new Set<string>();
    for (const c of activeCards) if (c.assignee) s.add(c.assignee);
    return [...s].sort((a, b) => a.localeCompare(b));
  }, [activeCards]);

  const allLabels = useMemo(() => {
    const s = new Set<string>();
    for (const c of activeCards) for (const lb of c.labels) s.add(lb);
    return [...s].sort((a, b) => a.localeCompare(b));
  }, [activeCards]);

  const hasFilters = Boolean(query.trim() || filterPriority || filterAssignee || filterLabel);

  const filteredActiveCards = useMemo(() => {
    const q = query.trim().toLowerCase();
    return activeCards.filter((c) => {
      if (filterPriority && c.priority !== filterPriority) return false;
      if (filterAssignee && c.assignee !== filterAssignee) return false;
      if (filterLabel && !c.labels.includes(filterLabel)) return false;
      if (q) {
        const hay = `${c.id} ${c.title} ${c.description} ${c.assignee} ${c.labels.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [activeCards, query, filterPriority, filterAssignee, filterLabel]);

  const cardsByCol = useMemo(() => {
    const map = new Map<string, KanbanCard[]>();
    for (const col of board.columns) map.set(col.id, []);
    for (const card of filteredActiveCards) {
      const list = map.get(card.column);
      if (list) list.push(card);
    }
    for (const list of map.values()) {
      list.sort((a, b) => a.position - b.position || a.created - b.created);
    }
    return map;
  }, [board.columns, filteredActiveCards]);

  const totalByCol = useMemo(() => {
    const map = new Map<string, number>();
    for (const c of activeCards) map.set(c.column, (map.get(c.column) ?? 0) + 1);
    return map;
  }, [activeCards]);

  const selectedCard = useMemo(
    () => (selectedCardId ? board.cards.find((c) => c.id === selectedCardId) ?? null : null),
    [board.cards, selectedCardId],
  );

  const handleMoveCard = async (cardId: string, toColumnId: string, position?: number) => {
    setError(null);
    try {
      const res = await api.kanbanMoveCard(cardId, { column: toColumnId, position });
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleArchiveCard = async (card: KanbanCard, archived: boolean) => {
    setError(null);
    try {
      const res = await api.kanbanUpdateCard(card.id, { archived });
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleAddColumn = async () => {
    const name = newColName.trim();
    if (!name) return;
    setError(null);
    try {
      const res = await api.kanbanAddColumn(board.id, name);
      setNewColName("");
      setAddingCol(false);
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleRenameColumn = async (colId: string, name: string) => {
    const trimmed = name.trim();
    if (!trimmed) return;
    setError(null);
    try {
      const res = await api.kanbanUpdateColumn(board.id, colId, { name: trimmed });
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleReorderColumn = async (colId: string, newIndex: number) => {
    setError(null);
    try {
      const res = await api.kanbanUpdateColumn(board.id, colId, { position: newIndex });
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const startDeleteColumn = (col: KanbanColumn) => {
    const fallback = board.columns.find((c) => c.id !== col.id)?.id ?? "";
    setMoveTargetColId(fallback);
    setDeletingCol(col);
  };

  const confirmDeleteColumn = async () => {
    if (!deletingCol) return;
    const colCards = board.cards.filter((c) => c.column === deletingCol.id);
    setError(null);
    try {
      const res = await api.kanbanDeleteColumn(
        board.id,
        deletingCol.id,
        colCards.length > 0 ? moveTargetColId : undefined,
      );
      setDeletingCol(null);
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setDeletingCol(null);
    }
  };

  const onDropCommit = async (columnId: string, index: number) => {
    const cid = draggingId;
    setDraggingId(null);
    setDropTarget(null);
    if (!cid) return;
    const card = board.cards.find((c) => c.id === cid);
    if (!card) return;
    // Adjust index when dragging downwards in the same column
    let targetIdx = index;
    if (card.column === columnId) {
      const list = cardsByCol.get(columnId) ?? [];
      const oldIdx = list.findIndex((c) => c.id === cid);
      if (oldIdx !== -1 && oldIdx < targetIdx) targetIdx = Math.max(0, targetIdx - 1);
      if (oldIdx === targetIdx) return;
    }
    await handleMoveCard(cid, columnId, targetIdx);
  };

  const deletingColCardCount = deletingCol
    ? board.cards.filter((c) => c.column === deletingCol.id).length
    : 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Filter strip */}
      <div
        className={`flex flex-wrap items-center gap-1.5 border-b border-line bg-surface/40 ${
          compact ? "px-2.5 py-2" : "px-4 py-2"
        }`}
      >
        <div className="relative flex min-w-[8rem] flex-1 items-center sm:max-w-xs">
          <LuSearch className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-fg-faint" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter cards…"
            aria-label="Filter cards"
            className="w-full rounded-lg border border-line bg-canvas py-1 pl-7 pr-6 text-xs text-fg outline-none focus:border-accent"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              className="absolute right-1.5 text-fg-faint hover:text-fg"
              aria-label="Clear search"
            >
              <LuX className="h-3 w-3" />
            </button>
          )}
        </div>

        <select
          aria-label="Filter by priority"
          value={filterPriority}
          onChange={(e) => setFilterPriority(e.target.value)}
          className="rounded-lg border border-line bg-canvas px-2 py-1 text-[11px] text-fg-muted outline-none focus:border-accent"
        >
          <option value="">All priorities</option>
          <option value="urgent">Urgent</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>

        {allAssignees.length > 0 && (
          <select
            aria-label="Filter by assignee"
            value={filterAssignee}
            onChange={(e) => setFilterAssignee(e.target.value)}
            className="max-w-[9rem] truncate rounded-lg border border-line bg-canvas px-2 py-1 text-[11px] text-fg-muted outline-none focus:border-accent"
          >
            <option value="">All assignees</option>
            {allAssignees.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        )}

        {allLabels.length > 0 && !compact && (
          <select
            aria-label="Filter by label"
            value={filterLabel}
            onChange={(e) => setFilterLabel(e.target.value)}
            className="max-w-[9rem] truncate rounded-lg border border-line bg-canvas px-2 py-1 text-[11px] text-fg-muted outline-none focus:border-accent"
          >
            <option value="">All labels</option>
            {allLabels.map((lb) => (
              <option key={lb} value={lb}>
                {lb}
              </option>
            ))}
          </select>
        )}

        {hasFilters && (
          <button
            type="button"
            onClick={() => {
              setQuery("");
              setFilterPriority("");
              setFilterAssignee("");
              setFilterLabel("");
            }}
            className="rounded-lg px-2 py-1 text-[11px] text-accent hover:bg-accent/10"
          >
            Reset
          </button>
        )}

        {onArchivedOpenChange && archivedCards.length > 0 && (
          <button
            type="button"
            onClick={() => onArchivedOpenChange(true)}
            className="ml-auto inline-flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-[11px] text-fg-muted transition hover:bg-fg/5 hover:text-fg"
          >
            <LuArchive className="h-3 w-3" />
            Archived ({archivedCards.length})
          </button>
        )}
      </div>

      {error && (
        <div className="flex items-center justify-between bg-danger/10 px-4 py-1.5 text-xs text-danger">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="opacity-70 hover:opacity-100">
            Dismiss
          </button>
        </div>
      )}

      {/* Columns area */}
      <div
        className={
          compact
            ? "flex-1 space-y-3 overflow-y-auto p-2.5"
            : "flex min-h-0 flex-1 items-start gap-3 overflow-x-auto overflow-y-hidden p-4"
        }
      >
        {board.columns.map((col, colIndex) => (
          <ColumnView
            key={col.id}
            board={board}
            column={col}
            colIndex={colIndex}
            totalColumns={board.columns.length}
            cards={cardsByCol.get(col.id) ?? []}
            unfilteredCount={totalByCol.get(col.id) ?? 0}
            compact={compact}
            draggingId={draggingId}
            dropTarget={dropTarget}
            openMenu={openMenu}
            setOpenMenu={setOpenMenu}
            onDragStart={(id) => setDraggingId(id)}
            onDragEnd={() => {
              setDraggingId(null);
              setDropTarget(null);
            }}
            onDragOverSlot={(index) => setDropTarget({ columnId: col.id, index })}
            onDropSlot={(index) => void onDropCommit(col.id, index)}
            onOpenCard={(card) => setSelectedCardId(card.id)}
            onMoveCard={(cardId, toColId, pos) => void handleMoveCard(cardId, toColId, pos)}
            onArchiveCard={(card) => void handleArchiveCard(card, true)}
            onAddCard={async (title) => {
              setError(null);
              try {
                const res = await api.kanbanAddCard(board.id, { title, column: col.id });
                onBoardChange(res.board);
                return true;
              } catch (e) {
                setError(e instanceof Error ? e.message : String(e));
                return false;
              }
            }}
            onRenameColumn={(name) => void handleRenameColumn(col.id, name)}
            onMoveColumn={(idx) => void handleReorderColumn(col.id, idx)}
            onDeleteColumn={() => startDeleteColumn(col)}
          />
        ))}

        {/* Add column */}
        <div className={compact ? "w-full" : "w-64 shrink-0"}>
          {addingCol ? (
            <div className="rounded-xl border border-line bg-surface p-2.5">
              <input
                autoFocus
                value={newColName}
                onChange={(e) => setNewColName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void handleAddColumn();
                  } else if (e.key === "Escape") {
                    setAddingCol(false);
                    setNewColName("");
                  }
                }}
                placeholder="Column name…"
                className="w-full rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
              />
              <div className="mt-2 flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void handleAddColumn()}
                  disabled={!newColName.trim()}
                  className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas transition hover:opacity-90 disabled:opacity-40"
                >
                  Add column
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAddingCol(false);
                    setNewColName("");
                  }}
                  className="rounded-lg px-2 py-1 text-xs text-fg-subtle hover:bg-fg/5 hover:text-fg"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setAddingCol(true)}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-line px-3 py-2.5 text-xs text-fg-subtle transition hover:border-accent/40 hover:bg-fg/5 hover:text-fg"
            >
              <LuPlus className="h-3.5 w-3.5" />
              Add column
            </button>
          )}
        </div>
      </div>

      {/* Card detail modal */}
      {selectedCard && (
        <KanbanCardModal
          board={board}
          card={selectedCard}
          agents={agents}
          parentSessionId={parentSessionId}
          onBoardChange={onBoardChange}
          onOpenSession={onOpenSession}
          onClose={() => setSelectedCardId(null)}
        />
      )}

      {/* Archived cards modal */}
      {archivedOpen && onArchivedOpenChange && (
        <Modal
          title={`Archived cards (${archivedCards.length})`}
          subtitle={board.name}
          onClose={() => onArchivedOpenChange(false)}
        >
          {archivedCards.length === 0 ? (
            <p className="py-6 text-center text-xs text-fg-faint">No archived cards on this board.</p>
          ) : (
            <ul className="space-y-2">
              {archivedCards.map((c) => {
                const colName = board.columns.find((col) => col.id === c.column)?.name ?? c.column;
                return (
                  <li
                    key={c.id}
                    className="flex items-center gap-2 rounded-xl border border-line bg-canvas/60 px-3 py-2"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        onArchivedOpenChange(false);
                        setSelectedCardId(c.id);
                      }}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[10px] text-fg-faint">{c.id}</span>
                        <span className="truncate text-xs font-medium text-fg">{c.title}</span>
                      </div>
                      <p className="text-[11px] text-fg-faint">Column: {colName}</p>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleArchiveCard(c, false)}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line px-2.5 py-1 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg"
                    >
                      <LuArchiveRestore className="h-3.5 w-3.5" />
                      Restore
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </Modal>
      )}

      {/* Column delete dialog */}
      {deletingCol && deletingColCardCount === 0 && (
        <ConfirmDialog
          title={`Delete column "${deletingCol.name}"?`}
          message="This column is empty and will be removed."
          confirmLabel="Delete column"
          onConfirm={() => void confirmDeleteColumn()}
          onCancel={() => setDeletingCol(null)}
        />
      )}

      {deletingCol && deletingColCardCount > 0 && (
        <Modal
          title={`Delete column "${deletingCol.name}"?`}
          subtitle={`Move its ${deletingColCardCount} card${deletingColCardCount === 1 ? "" : "s"} first`}
          onClose={() => setDeletingCol(null)}
          footer={
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeletingCol(null)}
                className="rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg hover:bg-fg/10"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!moveTargetColId}
                onClick={() => void confirmDeleteColumn()}
                className="rounded-lg bg-danger/15 px-3 py-1.5 text-xs font-medium text-danger ring-1 ring-inset ring-danger/30 hover:bg-danger/25 disabled:opacity-40"
              >
                Move cards & delete
              </button>
            </div>
          }
        >
          <label className="block space-y-1.5 text-xs text-fg-muted">
            <span>Move cards to:</span>
            <select
              value={moveTargetColId}
              onChange={(e) => setMoveTargetColId(e.target.value)}
              className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs text-fg outline-none focus:border-accent"
            >
              {board.columns
                .filter((c) => c.id !== deletingCol.id)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
            </select>
          </label>
        </Modal>
      )}
    </div>
  );
}

function ColumnView({
  board,
  column,
  colIndex,
  totalColumns,
  cards,
  unfilteredCount,
  compact,
  draggingId,
  dropTarget,
  openMenu,
  setOpenMenu,
  onDragStart,
  onDragEnd,
  onDragOverSlot,
  onDropSlot,
  onOpenCard,
  onMoveCard,
  onArchiveCard,
  onAddCard,
  onRenameColumn,
  onMoveColumn,
  onDeleteColumn,
}: {
  board: KanbanBoard;
  column: KanbanColumn;
  colIndex: number;
  totalColumns: number;
  cards: KanbanCard[];
  unfilteredCount: number;
  compact: boolean;
  draggingId: string | null;
  dropTarget: { columnId: string; index: number } | null;
  openMenu: string | null;
  setOpenMenu: (id: string | null) => void;
  onDragStart: (cardId: string) => void;
  onDragEnd: () => void;
  onDragOverSlot: (index: number) => void;
  onDropSlot: (index: number) => void;
  onOpenCard: (card: KanbanCard) => void;
  onMoveCard: (cardId: string, toColId: string, position?: number) => void;
  onArchiveCard: (card: KanbanCard) => void;
  onAddCard: (title: string) => Promise<boolean>;
  onRenameColumn: (name: string) => void;
  onMoveColumn: (position: number) => void;
  onDeleteColumn: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [colName, setColName] = useState(column.name);
  const [addingCard, setAddingCard] = useState(false);
  const [newCardTitle, setNewCardTitle] = useState("");
  const [submittingCard, setSubmittingCard] = useState(false);
  const addInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setColName(column.name);
  }, [column.name]);

  const submitNewCard = async () => {
    const t = newCardTitle.trim();
    if (!t || submittingCard) return;
    setSubmittingCard(true);
    try {
      const ok = await onAddCard(t);
      if (ok) {
        setNewCardTitle("");
        setTimeout(() => addInputRef.current?.focus(), 0);
      }
    } finally {
      setSubmittingCard(false);
    }
  };

  const colMenuKey = `col:${column.id}`;
  const isOverColumnEnd =
    dropTarget?.columnId === column.id && dropTarget.index === cards.length;

  return (
    <section
      aria-label={column.name}
      onDragOver={(e) => {
        if (!draggingId) return;
        e.preventDefault();
        if (dropTarget?.columnId !== column.id) onDragOverSlot(cards.length);
      }}
      onDrop={(e) => {
        if (!draggingId) return;
        e.preventDefault();
        onDropSlot(
          dropTarget?.columnId === column.id ? dropTarget.index : cards.length,
        );
      }}
      className={`flex flex-col rounded-xl border border-line bg-surface/80 ${
        compact ? "w-full" : "max-h-full w-72 shrink-0"
      }`}
    >
      {/* Column Header */}
      <div className="flex items-center gap-2 border-b border-line/70 px-3 py-2">
        {renaming ? (
          <input
            autoFocus
            value={colName}
            onChange={(e) => setColName(e.target.value)}
            onBlur={() => {
              setRenaming(false);
              if (colName.trim() && colName.trim() !== column.name) {
                onRenameColumn(colName.trim());
              } else {
                setColName(column.name);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.currentTarget.blur();
              } else if (e.key === "Escape") {
                setColName(column.name);
                setRenaming(false);
              }
            }}
            className="min-w-0 flex-1 rounded border border-accent bg-canvas px-1.5 py-0.5 text-xs font-semibold text-fg outline-none"
          />
        ) : (
          <h3 className="min-w-0 flex-1 truncate text-xs font-semibold text-fg">
            {column.name}
          </h3>
        )}
        <span className="rounded-full bg-fg/10 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-fg-subtle">
          {cards.length === unfilteredCount
            ? unfilteredCount
            : `${cards.length}/${unfilteredCount}`}
        </span>
        <div className="relative">
          <button
            type="button"
            aria-label={`Column actions for ${column.name}`}
            onClick={(e) => {
              e.stopPropagation();
              setOpenMenu(openMenu === colMenuKey ? null : colMenuKey);
            }}
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
          >
            <LuEllipsis className="h-3.5 w-3.5" />
          </button>
          {openMenu === colMenuKey && (
            <div
              onClick={(e) => e.stopPropagation()}
              className="absolute right-0 top-full z-30 mt-1 w-40 rounded-xl border border-line bg-surface py-1 text-xs shadow-pop"
            >
              <button
                type="button"
                onClick={() => {
                  setOpenMenu(null);
                  setRenaming(true);
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
              >
                <LuPencil className="h-3.5 w-3.5" />
                Rename
              </button>
              {colIndex > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onMoveColumn(colIndex - 1);
                  }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                >
                  <LuArrowLeft className="h-3.5 w-3.5" />
                  Move left
                </button>
              )}
              {colIndex < totalColumns - 1 && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onMoveColumn(colIndex + 1);
                  }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                >
                  <LuArrowRight className="h-3.5 w-3.5" />
                  Move right
                </button>
              )}
              {totalColumns > 1 && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onDeleteColumn();
                  }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-danger/80 hover:bg-danger/10 hover:text-danger"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                  Delete column
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Cards list */}
      <div className={`space-y-2 p-2 ${compact ? "" : "min-h-[3rem] flex-1 overflow-y-auto"}`}>
        {cards.map((card, idx) => {
          const isDropBefore =
            dropTarget?.columnId === column.id && dropTarget.index === idx;
          const cardMenuKey = `card:${card.id}`;
          const overdue = isCardOverdue(card.due, card.archived);
          const noteCount = card.activity.filter((a) => a.note).length;

          return (
            <div
              key={card.id}
              onDragOver={(e) => {
                if (!draggingId) return;
                e.preventDefault();
                e.stopPropagation();
                const rect = e.currentTarget.getBoundingClientRect();
                const after = e.clientY > rect.top + rect.height / 2;
                onDragOverSlot(after ? idx + 1 : idx);
              }}
              onDrop={(e) => {
                if (!draggingId) return;
                e.preventDefault();
                e.stopPropagation();
                const rect = e.currentTarget.getBoundingClientRect();
                const after = e.clientY > rect.top + rect.height / 2;
                onDropSlot(after ? idx + 1 : idx);
              }}
            >
              {isDropBefore && (
                <div className="mb-1.5 h-0.5 rounded-full bg-accent" />
              )}
              <div
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.effectAllowed = "move";
                  e.dataTransfer.setData("text/plain", card.id);
                  onDragStart(card.id);
                }}
                onDragEnd={onDragEnd}
                onClick={() => onOpenCard(card)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onOpenCard(card);
                  }
                }}
                className={`group relative cursor-pointer rounded-xl border border-line bg-canvas p-2.5 text-left transition hover:border-accent/40 ${
                  draggingId === card.id ? "opacity-40" : ""
                }`}
              >
                <div className="flex items-start gap-1.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-[10px] text-fg-faint">
                        {card.id}
                      </span>
                      {card.priority && (
                        <span
                          className={`rounded-full px-1.5 py-0.2 text-[10px] font-medium capitalize ${PRIORITY_STYLE[card.priority]}`}
                        >
                          {card.priority}
                        </span>
                      )}
                      {card.sessionId && (
                        <span
                          title={`Linked chat: ${card.sessionId}`}
                          className="inline-flex items-center gap-0.5 rounded-full bg-accent/15 px-1.5 py-0.2 text-[10px] text-accent"
                        >
                          <LuBot className="h-2.5 w-2.5" />
                          chat
                        </span>
                      )}
                    </div>
                    <p className="mt-1 break-words text-xs font-medium leading-snug text-fg">
                      {card.title}
                    </p>
                  </div>

                  {/* Card action menu */}
                  <div className="relative shrink-0">
                    <button
                      type="button"
                      aria-label={`Actions for card ${card.title}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setOpenMenu(openMenu === cardMenuKey ? null : cardMenuKey);
                      }}
                      className="rounded p-1 text-fg-faint opacity-0 transition hover:bg-fg/10 hover:text-fg focus:opacity-100 group-hover:opacity-100"
                    >
                      <LuEllipsis className="h-3.5 w-3.5" />
                    </button>
                    {openMenu === cardMenuKey && (
                      <div
                        onClick={(e) => e.stopPropagation()}
                        className="absolute right-0 top-full z-30 mt-1 w-44 rounded-xl border border-line bg-surface py-1 text-xs shadow-pop"
                      >
                        {idx > 0 && (
                          <button
                            type="button"
                            onClick={() => {
                              setOpenMenu(null);
                              onMoveCard(card.id, column.id, idx - 1);
                            }}
                            className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                          >
                            <LuArrowUp className="h-3.5 w-3.5" />
                            Move up
                          </button>
                        )}
                        {idx < cards.length - 1 && (
                          <button
                            type="button"
                            onClick={() => {
                              setOpenMenu(null);
                              onMoveCard(card.id, column.id, idx + 1);
                            }}
                            className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                          >
                            <LuArrowDown className="h-3.5 w-3.5" />
                            Move down
                          </button>
                        )}
                        {board.columns
                          .filter((c) => c.id !== column.id)
                          .map((other) => (
                            <button
                              key={other.id}
                              type="button"
                              onClick={() => {
                                setOpenMenu(null);
                                onMoveCard(card.id, other.id);
                              }}
                              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                            >
                              <LuArrowRight className="h-3.5 w-3.5 shrink-0" />
                              <span className="truncate">Move to {other.name}</span>
                            </button>
                          ))}
                        <div className="my-1 border-t border-line" />
                        <button
                          type="button"
                          onClick={() => {
                            setOpenMenu(null);
                            onArchiveCard(card);
                          }}
                          className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-fg-muted hover:bg-fg/5 hover:text-fg"
                        >
                          <LuArchive className="h-3.5 w-3.5" />
                          Archive
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                {/* Labels */}
                {card.labels.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {card.labels.map((lb) => (
                      <span
                        key={lb}
                        className="rounded-full bg-fg/8 px-1.5 py-0.2 text-[10px] text-fg-muted"
                      >
                        {lb}
                      </span>
                    ))}
                  </div>
                )}

                {/* Meta footer */}
                {(card.assignee || card.due || noteCount > 0) && (
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px] text-fg-faint">
                    {card.assignee && (
                      <span className="inline-flex max-w-[8rem] items-center gap-1 truncate">
                        <LuUser className="h-2.5 w-2.5 shrink-0" />
                        <span className="truncate">{card.assignee}</span>
                      </span>
                    )}
                    {card.due && (
                      <span
                        className={`inline-flex items-center gap-1 ${
                          overdue ? "font-medium text-danger" : ""
                        }`}
                      >
                        <LuCalendar className="h-2.5 w-2.5" />
                        {card.due}
                        {overdue ? " (Overdue)" : ""}
                      </span>
                    )}
                    {noteCount > 0 && (
                      <span className="ml-auto inline-flex items-center gap-0.5 tabular-nums">
                        <LuMessageSquare className="h-2.5 w-2.5" />
                        {noteCount}
                      </span>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}

        {isOverColumnEnd && <div className="h-0.5 rounded-full bg-accent" />}
      </div>

      {/* Add card footer */}
      <div className="border-t border-line/60 p-2">
        {addingCard ? (
          <div className="space-y-1.5">
            <input
              ref={addInputRef}
              autoFocus
              value={newCardTitle}
              onChange={(e) => setNewCardTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void submitNewCard();
                } else if (e.key === "Escape") {
                  setAddingCard(false);
                  setNewCardTitle("");
                }
              }}
              placeholder="Card title… (Enter to add)"
              className="w-full rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
            />
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={submittingCard || !newCardTitle.trim()}
                onClick={() => void submitNewCard()}
                className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas transition hover:opacity-90 disabled:opacity-40"
              >
                Add
              </button>
              <button
                type="button"
                onClick={() => {
                  setAddingCard(false);
                  setNewCardTitle("");
                }}
                className="rounded-lg px-2 py-1 text-xs text-fg-subtle hover:bg-fg/5 hover:text-fg"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setAddingCard(true)}
            className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-fg-subtle transition hover:bg-fg/5 hover:text-fg"
          >
            <LuPlus className="h-3.5 w-3.5" />
            Add a card
          </button>
        )}
      </div>
    </section>
  );
}
