import { useEffect, useMemo, useState } from "react";
import { Streamdown } from "streamdown";
import {
  LuArchive,
  LuArchiveRestore,
  LuBot,
  LuCalendar,
  LuExternalLink,
  LuFlag,
  LuGitFork,
  LuMessageSquare,
  LuPlay,
  LuTrash2,
} from "react-icons/lu";
import {
  api,
  type ChatMode,
  type KanbanActivity,
  type KanbanBoard,
  type KanbanCard,
  type KanbanPriority,
} from "../api";
import type { PlaceAgent } from "../session-folders";
import { ConfirmDialog, Modal } from "./Modal";

const PRIORITIES: { value: KanbanPriority; label: string }[] = [
  { value: "", label: "None" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
  { value: "urgent", label: "Urgent" },
];

export function isCardOverdue(due: string | null, archived: boolean): boolean {
  if (!due || archived) return false;
  const today = new Date().toISOString().slice(0, 10);
  return due < today;
}

function formatTime(ms: number): string {
  try {
    return new Date(ms).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function describeActivity(a: KanbanActivity): string {
  if (a.did === "created") return a.column ? `created in ${a.column}` : "created card";
  if (a.did === "moved") {
    if (a.from && a.to && a.from === a.to) return `reordered in ${a.to}`;
    return `moved ${a.from ?? "?"} → ${a.to ?? "?"}`;
  }
  if (a.did === "edited") {
    return a.fields?.length ? `updated ${a.fields.join(", ")}` : "edited card";
  }
  if (a.did === "archived") return "archived card";
  if (a.did === "restored") return a.column ? `restored to ${a.column}` : "restored card";
  return "added a note";
}

export function KanbanCardModal({
  board,
  card,
  agents = [],
  parentSessionId,
  onBoardChange,
  onOpenSession,
  onClose,
}: {
  board: KanbanBoard;
  card: KanbanCard;
  agents?: readonly PlaceAgent[];
  /** When opened inside a chat's Board panel, spawning launches a child subagent of this chat. */
  parentSessionId?: string;
  onBoardChange: (board: KanbanBoard) => void;
  onOpenSession?: (sessionId: string) => void;
  onClose: () => void;
}) {
  const [title, setTitle] = useState(card.title);
  const [column, setColumn] = useState(card.column);
  const [description, setDescription] = useState(card.description);
  const [previewDesc, setPreviewDesc] = useState(Boolean(card.description.trim()));
  const [labelsInput, setLabelsInput] = useState(card.labels.join(", "));
  const [assignee, setAssignee] = useState(card.assignee);
  const [priority, setPriority] = useState<KanbanPriority>(card.priority);
  const [due, setDue] = useState(card.due ?? "");
  const [dirty, setDirty] = useState(false);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [noteText, setNoteText] = useState("");
  const [addingNote, setAddingNote] = useState(false);

  // Spawn agent controls
  const [spawnOpen, setSpawnOpen] = useState(false);
  const [modes, setModes] = useState<ChatMode[]>([]);
  const [spawnAgentId, setSpawnAgentId] = useState<string>(agents[0]?.id ?? "");
  const [spawnMode, setSpawnMode] = useState<string>("code");
  const [spawning, setSpawning] = useState(false);

  // Sync external live updates into the form when the user hasn't started editing.
  useEffect(() => {
    if (dirty) return;
    setTitle(card.title);
    setColumn(card.column);
    setDescription(card.description);
    setLabelsInput(card.labels.join(", "));
    setAssignee(card.assignee);
    setPriority(card.priority);
    setDue(card.due ?? "");
  }, [
    dirty,
    card.id,
    card.title,
    card.column,
    card.description,
    card.labels,
    card.assignee,
    card.priority,
    card.due,
  ]);

  useEffect(() => {
    if (!spawnOpen || modes.length > 0) return;
    api
      .modes()
      .then((r) => setModes(r.modes))
      .catch(() => {});
  }, [spawnOpen, modes.length]);

  const parsedLabels = useMemo(
    () =>
      labelsInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    [labelsInput],
  );

  const overdue = isCardOverdue(due || null, card.archived);
  const newestFirstActivity = useMemo(
    () => [...card.activity].reverse(),
    [card.activity],
  );

  const save = async () => {
    if (saving) return;
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setError("Title cannot be empty");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      let nextBoard = board;
      if (column !== card.column && !card.archived) {
        const moved = await api.kanbanMoveCard(card.id, { column });
        nextBoard = moved.board;
      }
      const res = await api.kanbanUpdateCard(card.id, {
        title: cleanTitle,
        description,
        labels: parsedLabels,
        assignee: assignee.trim(),
        priority,
        due: due.trim() || null,
      });
      nextBoard = res.board;
      setDirty(false);
      onBoardChange(nextBoard);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const toggleArchive = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await api.kanbanUpdateCard(card.id, { archived: !card.archived });
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const doDelete = async () => {
    setConfirmDelete(false);
    setSaving(true);
    setError(null);
    try {
      await api.kanbanDeleteCard(card.id);
      const refreshed = await api.kanbanBoard(board.id);
      if (refreshed.board) onBoardChange(refreshed.board);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setSaving(false);
    }
  };

  const submitNote = async () => {
    const text = noteText.trim();
    if (!text || addingNote) return;
    setAddingNote(true);
    setError(null);
    try {
      const res = await api.kanbanAddCardNote(card.id, text);
      setNoteText("");
      onBoardChange(res.board);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setAddingNote(false);
    }
  };

  const launchAgent = async () => {
    if (spawning) return;
    setSpawning(true);
    setError(null);
    try {
      const res = await api.kanbanSpawnCard(card.id, {
        sessionId: parentSessionId,
        agentId: spawnAgentId || undefined,
        mode: spawnMode || undefined,
      });
      onBoardChange(res.board);
      setSpawnOpen(false);
      if (res.kind === "session" && onOpenSession) {
        onClose();
        onOpenSession(res.sessionId);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSpawning(false);
    }
  };

  const currentColName =
    board.columns.find((c) => c.id === card.column)?.name ?? card.column;

  return (
    <>
      <Modal
        wide
        title={
          <span className="inline-flex items-center gap-2">
            <span className="rounded bg-fg/10 px-1.5 py-0.5 font-mono text-[11px] font-normal text-fg-muted">
              {card.id}
            </span>
            <span className="truncate">{card.title}</span>
            {card.archived && (
              <span className="rounded-full bg-warn/15 px-2 py-0.5 text-[10px] font-medium text-warn">
                Archived
              </span>
            )}
          </span>
        }
        subtitle={`${board.name} · ${currentColName}`}
        onClose={onClose}
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={toggleArchive}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg disabled:opacity-50"
              >
                {card.archived ? (
                  <>
                    <LuArchiveRestore className="h-3.5 w-3.5" />
                    Restore
                  </>
                ) : (
                  <>
                    <LuArchive className="h-3.5 w-3.5" />
                    Archive
                  </>
                )}
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => setConfirmDelete(true)}
                className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs text-danger/80 transition hover:bg-danger/10 hover:text-danger disabled:opacity-50"
              >
                <LuTrash2 className="h-3.5 w-3.5" />
                Delete
              </button>
            </div>
            <div className="flex items-center gap-2">
              {dirty && (
                <span className="text-[11px] text-fg-faint">Unsaved changes</span>
              )}
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg bg-fg/5 px-3 py-1.5 text-xs text-fg transition hover:bg-fg/10"
              >
                Close
              </button>
              <button
                type="button"
                disabled={saving || !dirty}
                onClick={save}
                className="rounded-lg bg-accent px-3.5 py-1.5 text-xs font-medium text-canvas transition hover:opacity-90 disabled:opacity-40"
              >
                {saving ? "Saving…" : "Save changes"}
              </button>
            </div>
          </div>
        }
      >
        <div className="space-y-4">
          {error && (
            <div className="rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">
              {error}
            </div>
          )}

          {/* Swarm dispatch / linked chat strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-canvas/60 px-3 py-2.5">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {card.sessionId ? (
                <>
                  <span className="inline-flex items-center gap-1.5 text-fg-muted">
                    <LuBot className="h-3.5 w-3.5 text-accent" />
                    Linked chat:
                  </span>
                  {onOpenSession ? (
                    <button
                      type="button"
                      onClick={() => {
                        onClose();
                        onOpenSession(card.sessionId!);
                      }}
                      className="inline-flex items-center gap-1 rounded-md bg-accent/15 px-2 py-0.5 font-mono text-[11px] text-accent transition hover:bg-accent/25"
                    >
                      {card.sessionId}
                      <LuExternalLink className="h-3 w-3" />
                    </button>
                  ) : (
                    <span className="font-mono text-[11px] text-fg-subtle">
                      {card.sessionId}
                    </span>
                  )}
                </>
              ) : (
                <span className="text-fg-subtle">
                  {parentSessionId
                    ? "Delegate this card to a parallel subagent in the current chat."
                    : "Start an agent chat to work through this card automatically."}
                </span>
              )}
            </div>
            {!card.archived && (
              <button
                type="button"
                onClick={() => setSpawnOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent transition hover:bg-accent/25"
              >
                {parentSessionId ? (
                  <>
                    <LuGitFork className="h-3.5 w-3.5" />
                    Spawn subagent
                  </>
                ) : (
                  <>
                    <LuPlay className="h-3.5 w-3.5" />
                    Run with agent
                  </>
                )}
              </button>
            )}
          </div>

          {spawnOpen && !card.archived && (
            <div className="flex flex-wrap items-end gap-2 rounded-xl border border-accent/30 bg-accent/5 p-3">
              {agents.length > 0 && (
                <label className="flex flex-col gap-1 text-[11px] text-fg-subtle">
                  Agent
                  <select
                    value={spawnAgentId}
                    onChange={(e) => setSpawnAgentId(e.target.value)}
                    className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
                  >
                    {agents.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <label className="flex flex-col gap-1 text-[11px] text-fg-subtle">
                Mode
                <select
                  value={spawnMode}
                  onChange={(e) => setSpawnMode(e.target.value)}
                  className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
                >
                  {(modes.length > 0
                    ? modes
                    : [
                        { id: "standard", name: "Standard" },
                        { id: "code", name: "Code" },
                        { id: "plan", name: "Plan (Read-Only)" },
                        { id: "semantic", name: "Semantic (Experimental)" },
                      ]
                  ).map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                disabled={spawning}
                onClick={launchAgent}
                className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-canvas transition hover:opacity-90 disabled:opacity-50"
              >
                <LuPlay className="h-3.5 w-3.5" />
                {spawning
                  ? "Starting…"
                  : parentSessionId
                    ? "Launch worker"
                    : "Start chat"}
              </button>
            </div>
          )}

          {/* Title */}
          <label className="block space-y-1">
            <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
              Title
            </span>
            <input
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
                setDirty(true);
              }}
              className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-sm text-fg outline-none focus:border-accent"
            />
          </label>

          {/* Metadata grid */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block space-y-1">
              <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                Column
              </span>
              <select
                value={column}
                disabled={card.archived}
                onChange={(e) => {
                  setColumn(e.target.value);
                  setDirty(true);
                }}
                className="w-full rounded-xl border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent disabled:opacity-50"
              >
                {board.columns.map((col) => (
                  <option key={col.id} value={col.id}>
                    {col.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                <LuFlag className="h-3 w-3" />
                Priority
              </span>
              <select
                value={priority}
                onChange={(e) => {
                  setPriority(e.target.value as KanbanPriority);
                  setDirty(true);
                }}
                className="w-full rounded-xl border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
              >
                {PRIORITIES.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                Assignee
              </span>
              <input
                list="kanban-agent-assignees"
                value={assignee}
                placeholder="Person or agent…"
                onChange={(e) => {
                  setAssignee(e.target.value);
                  setDirty(true);
                }}
                className="w-full rounded-xl border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
              />
              <datalist id="kanban-agent-assignees">
                {agents.map((a) => (
                  <option key={a.id} value={a.name} />
                ))}
              </datalist>
            </label>

            <label className="block space-y-1">
              <span className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                <LuCalendar className="h-3 w-3" />
                Due date
                {overdue && (
                  <span className="ml-1 rounded bg-danger/15 px-1 py-0.2 text-[10px] font-semibold normal-case text-danger">
                    Overdue
                  </span>
                )}
              </span>
              <input
                type="date"
                value={due}
                onChange={(e) => {
                  setDue(e.target.value);
                  setDirty(true);
                }}
                className="w-full rounded-xl border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
              />
            </label>
          </div>

          {/* Labels */}
          <label className="block space-y-1">
            <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
              Labels (comma-separated)
            </span>
            <input
              value={labelsInput}
              placeholder="backend, bug, swarm…"
              onChange={(e) => {
                setLabelsInput(e.target.value);
                setDirty(true);
              }}
              className="w-full rounded-xl border border-line bg-canvas px-3 py-1.5 text-xs text-fg outline-none focus:border-accent"
            />
            {parsedLabels.length > 0 && (
              <div className="flex flex-wrap gap-1 pt-1">
                {parsedLabels.map((lb) => (
                  <span
                    key={lb}
                    className="rounded-full bg-accent/10 px-2 py-0.5 text-[11px] text-accent"
                  >
                    {lb}
                  </span>
                ))}
              </div>
            )}
          </label>

          {/* Description */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                Description
              </span>
              <div className="inline-flex rounded-lg border border-line bg-canvas p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setPreviewDesc(false)}
                  className={`rounded-md px-2 py-0.5 transition ${
                    !previewDesc
                      ? "bg-fg/10 text-fg"
                      : "text-fg-subtle hover:text-fg"
                  }`}
                >
                  Write
                </button>
                <button
                  type="button"
                  onClick={() => setPreviewDesc(true)}
                  className={`rounded-md px-2 py-0.5 transition ${
                    previewDesc
                      ? "bg-fg/10 text-fg"
                      : "text-fg-subtle hover:text-fg"
                  }`}
                >
                  Preview
                </button>
              </div>
            </div>
            {previewDesc ? (
              <div
                onClick={() => setPreviewDesc(false)}
                className="md min-h-[5.5rem] cursor-text rounded-xl border border-line bg-canvas/70 px-3 py-2 text-xs text-fg"
                title="Click to edit"
              >
                {description.trim() ? (
                  <Streamdown shikiTheme={["github-light", "github-dark"]}>
                    {description}
                  </Streamdown>
                ) : (
                  <span className="text-fg-faint">No description — click to add one.</span>
                )}
              </div>
            ) : (
              <textarea
                rows={5}
                value={description}
                placeholder="Context, acceptance criteria, notes (Markdown supported)…"
                onChange={(e) => {
                  setDescription(e.target.value);
                  setDirty(true);
                }}
                className="w-full rounded-xl border border-line bg-canvas px-3 py-2 text-xs leading-relaxed text-fg outline-none focus:border-accent"
              />
            )}
          </div>

          {/* Activity & Notes */}
          <div className="space-y-2 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-fg-faint">
                <LuMessageSquare className="h-3.5 w-3.5" />
                Activity ({card.activity.length})
              </span>
            </div>

            <div className="flex gap-2">
              <input
                value={noteText}
                onChange={(e) => setNoteText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void submitNote();
                  }
                }}
                placeholder="Add a progress note or instruction…"
                className="min-w-0 flex-1 rounded-xl border border-line bg-canvas px-3 py-1.5 text-xs text-fg outline-none focus:border-accent"
              />
              <button
                type="button"
                disabled={addingNote || !noteText.trim()}
                onClick={() => void submitNote()}
                className="rounded-xl border border-line bg-fg/5 px-3 py-1.5 text-xs text-fg transition hover:bg-fg/10 disabled:opacity-40"
              >
                {addingNote ? "Adding…" : "Add note"}
              </button>
            </div>

            <ul className="max-h-56 space-y-2 overflow-y-auto pr-1">
              {newestFirstActivity.map((entry, idx) => {
                const agentChat = entry.by.kind === "agent" ? entry.by.chat : null;
                return (
                <li
                  key={`${entry.at}-${idx}`}
                  className="rounded-xl border border-line/70 bg-canvas/50 px-3 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    {!agentChat ? (
                      <span className="font-medium text-fg">You</span>
                    ) : onOpenSession ? (
                      <button
                        type="button"
                        onClick={() => {
                          onClose();
                          onOpenSession(agentChat.id);
                        }}
                        className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
                        title={`Open chat ${agentChat.id}`}
                      >
                        <LuBot className="h-3 w-3" />
                        {agentChat.title}
                      </button>
                    ) : (
                      <span className="inline-flex items-center gap-1 font-medium text-accent">
                        <LuBot className="h-3 w-3" />
                        {agentChat.title}
                      </span>
                    )}
                    <span className="text-fg-subtle">{describeActivity(entry)}</span>
                    <span className="ml-auto text-[10px] text-fg-faint">
                      {formatTime(entry.at)}
                    </span>
                  </div>
                  {entry.note && (
                    <p className="mt-1 whitespace-pre-wrap text-xs text-fg-muted">
                      {entry.note}
                    </p>
                  )}
                </li>
                );
              })}
            </ul>
          </div>
        </div>
      </Modal>

      {confirmDelete && (
        <ConfirmDialog
          title={`Delete "${card.title}"?`}
          message="This permanently removes the card and its activity history. Archive it instead if you want to keep a record."
          confirmLabel="Delete card"
          onConfirm={() => void doDelete()}
          onCancel={() => setConfirmDelete(false)}
        />
      )}
    </>
  );
}
