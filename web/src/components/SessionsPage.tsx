import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  LuMessagesSquare,
  LuPin,
  LuPinOff,
  LuSearch,
  LuSquare,
  LuSquareCheck,
  LuTrash2,
  LuX,
} from "react-icons/lu";
import type { Session, SessionStatus } from "../api";
import {
  folderFrom,
  folderKeys,
  groupByFolder,
  sortFolders,
  type Places,
} from "../session-folders";
import { when } from "../time";
import { useFolderPrefs, useOpenFolders } from "../use-session-folders";
import { ChatsHeading, FolderTree } from "./FolderTree";
import { ConfirmDialog } from "./Modal";

const STATUS_STYLE: Record<SessionStatus, string> = {
  running: "bg-accent animate-pulse",
  idle: "bg-fg-faint",
  error: "bg-danger",
  interrupted: "bg-warn",
};

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className="flex items-baseline gap-1.5 rounded-lg bg-raised/60 px-2.5 py-1">
      <dd className={`text-sm tabular-nums ${tone ?? "text-fg"}`}>{value}</dd>
      <dt className="text-[11px] text-fg-subtle">{label}</dt>
    </div>
  );
}

/**
 * Every session, not just the few the sidebar has room for — with search,
 * folder grouping (Home & Projects), and optional `?folder=` filtering.
 */
export function SessionsPage({
  sessions,
  places,
  onSelect,
  onNewChat,
  onDelete,
  onBulkDelete,
  onPin,
}: {
  sessions: Session[];
  places: Places | null | undefined;
  onSelect: (id: string) => void;
  onNewChat: (workspace?: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onBulkDelete?: (ids: string[]) => Promise<void>;
  onPin: (id: string, pinned: boolean) => Promise<void>;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const folderParam = searchParams.get("folder");
  const [query, setQuery] = useState("");
  const [pendingDelete, setPendingDelete] = useState<Session | null>(null);
  const [selecting, setSelecting] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [confirmBulk, setConfirmBulk] = useState(false);
  const [deletingBulk, setDeletingBulk] = useState(false);
  const lastClickedRef = useRef<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const running = sessions.filter((s) => s.status === "running").length;
  const pinnedCount = sessions.filter((s) => s.pinned).length;

  const { grouping, sort, order, setGrouping, setSort, move } = useFolderPrefs();
  const existingKeys = useMemo(() => (places ? folderKeys(places) : []), [places]);

  const searching = query.trim().length > 0;
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => (s.title + s.workspace).toLowerCase().includes(q));
  }, [sessions, query]);

  const allFolders = useMemo(
    () => (places ? sortFolders(groupByFolder(matches, places), sort, order) : []),
    [places, matches, sort, order],
  );
  const focusedFolder = useMemo(
    () => folderFrom(allFolders, folderParam),
    [allFolders, folderParam],
  );
  const visibleFolders = useMemo(() => {
    if (focusedFolder) return [focusedFolder];
    if (searching) return allFolders.filter((f) => f.sessions.length > 0);
    return allFolders;
  }, [allFolders, focusedFolder, searching]);

  const openFolders = useOpenFolders("sessionsOpenFolders", () => true, searching, existingKeys);

  useEffect(() => {
    if (focusedFolder) openFolders.set(focusedFolder.key, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusedFolder?.key]);

  const showFolders = Boolean(places) && (grouping === "folders" || Boolean(focusedFolder));

  // Prune any selected IDs that no longer exist.
  useEffect(() => {
    const alive = new Set(sessions.map((s) => s.id));
    setSelectedIds((prev) => {
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (alive.has(id)) next.add(id);
        else changed = true;
      }
      return changed ? next : prev;
    });
  }, [sessions]);

  const visibleSessionIds = useMemo(() => {
    if (showFolders) {
      return visibleFolders.flatMap((f) => f.sessions.map((s) => s.id));
    }
    return matches.map((s) => s.id);
  }, [showFolders, visibleFolders, matches]);

  const toggleSelect = (id: string, shiftKey = false) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (shiftKey && lastClickedRef.current) {
        const a = visibleSessionIds.indexOf(lastClickedRef.current);
        const b = visibleSessionIds.indexOf(id);
        if (a >= 0 && b >= 0) {
          const [lo, hi] = a < b ? [a, b] : [b, a];
          for (let i = lo; i <= hi; i++) next.add(visibleSessionIds[i]);
          return next;
        }
      }
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    lastClickedRef.current = id;
  };

  const performBulkDelete = async () => {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    setConfirmBulk(false);
    setDeletingBulk(true);
    setError(null);
    try {
      if (onBulkDelete) {
        await onBulkDelete(ids);
      } else {
        for (const id of ids) await onDelete(id);
      }
      setSelectedIds(new Set());
      setSelecting(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setDeletingBulk(false);
    }
  };

  const startInFolder = async (path: string | null) => {
    if (path === null) return;
    setError(null);
    try {
      await onNewChat(path);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const renderRow = (s: Session, showPath = true) => {
    const isChecked = selectedIds.has(s.id);
    return (
      <li
        key={s.id}
        onClick={(e) => {
          if (selecting) {
            toggleSelect(s.id, e.shiftKey);
          } else {
            onSelect(s.id);
          }
        }}
        className={`group flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 transition ${
          isChecked
            ? "border-accent/50 bg-accent/10"
            : "border-line bg-raised/40 hover:bg-fg/5"
        }`}
      >
        {selecting && (
          <button
            type="button"
            aria-label={isChecked ? `Deselect ${s.title}` : `Select ${s.title}`}
            onClick={(e) => {
              e.stopPropagation();
              toggleSelect(s.id, e.shiftKey);
            }}
            className="shrink-0 text-fg-muted hover:text-accent"
          >
            {isChecked ? (
              <LuSquareCheck className="h-4 w-4 text-accent" />
            ) : (
              <LuSquare className="h-4 w-4" />
            )}
          </button>
        )}
        <span className={`h-2 w-2 shrink-0 rounded-full ${STATUS_STYLE[s.status]}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <p className="truncate text-sm text-fg">{s.title}</p>
            {s.pinned && <LuPin className="h-3 w-3 shrink-0 text-accent/70" title="Pinned" />}
          </div>
          {showPath && (
            <p className="truncate font-mono text-[11px] text-fg-faint" title={s.workspace}>
              {s.workspace}
            </p>
          )}
        </div>
        <span className="shrink-0 text-[11px] text-fg-faint">{when(s.updated_at)}</span>
        {!selecting && (
          <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition group-hover:opacity-100">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                void onPin(s.id, !s.pinned);
              }}
              className="rounded p-1.5 text-fg-subtle hover:text-accent"
              title={s.pinned ? "Unpin" : "Pin"}
            >
              {s.pinned ? <LuPinOff className="h-3.5 w-3.5" /> : <LuPin className="h-3.5 w-3.5" />}
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setPendingDelete(s);
              }}
              className="rounded p-1.5 text-fg-subtle hover:text-danger"
              title="Delete session"
            >
              <LuTrash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </li>
    );
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto w-full max-w-3xl">
          <header className="rounded-2xl border border-line bg-gradient-to-br from-accent/10 via-transparent to-transparent px-5 py-5">
            <div className="flex items-start gap-3">
              <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-accent/12 text-accent">
                <LuMessagesSquare className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-fg">Sessions</h2>
                <p className="mt-0.5 max-w-xl text-sm text-fg-muted">
                  Every task you have handed to pi. Each one runs on the server, so you can close
                  the tab and pick it back up here once it is done.
                </p>
              </div>
            </div>

            <dl className="mt-4 flex flex-wrap items-center gap-2">
              <Stat label="total" value={sessions.length} />
              <Stat label="running" value={running} tone="text-accent" />
              <Stat label="pinned" value={pinnedCount} />
              {sessions.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setSelecting((v) => !v);
                    setSelectedIds(new Set());
                    lastClickedRef.current = null;
                  }}
                  className={`ml-auto inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition ${
                    selecting
                      ? "border-accent/40 bg-accent/12 text-accent"
                      : "border-line bg-surface/60 text-fg-muted hover:text-fg"
                  }`}
                >
                  <LuSquareCheck className="h-3.5 w-3.5" />
                  {selecting ? "Done selecting" : "Select"}
                </button>
              )}
            </dl>
          </header>

          {selecting && (
            <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-xs">
              <span className="font-medium text-fg">
                {selectedIds.size} selected
              </span>
              <button
                type="button"
                onClick={() => setSelectedIds(new Set(visibleSessionIds))}
                className="rounded px-2 py-0.5 text-fg-muted hover:bg-fg/10 hover:text-fg"
              >
                Select all ({visibleSessionIds.length})
              </button>
              {selectedIds.size > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedIds(new Set())}
                  className="rounded px-2 py-0.5 text-fg-muted hover:bg-fg/10 hover:text-fg"
                >
                  Clear
                </button>
              )}
              <button
                type="button"
                disabled={selectedIds.size === 0 || deletingBulk}
                onClick={() => setConfirmBulk(true)}
                className="ml-auto inline-flex items-center gap-1 rounded-lg bg-danger/15 px-2.5 py-1 text-xs font-medium text-danger ring-1 ring-inset ring-danger/30 transition hover:bg-danger/25 disabled:opacity-40"
              >
                <LuTrash2 className="h-3.5 w-3.5" />
                {deletingBulk ? "Deleting…" : `Delete selected (${selectedIds.size})`}
              </button>
            </div>
          )}

          {error && (
            <p className="mt-3 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>
          )}

          <div className="relative mt-4">
            <LuSearch className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-faint" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name or workspace…"
              className="w-full rounded-lg border border-line bg-raised/60 py-2 pl-9 pr-3 text-sm outline-none placeholder:text-fg-faint focus:border-accent/60"
            />
            {query && (
              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[11px] text-fg-faint">
                {matches.length} of {sessions.length}
              </span>
            )}
          </div>

          {focusedFolder && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-line bg-raised/50 px-3 py-1.5 text-xs text-fg-muted">
              <span>
                Showing folder <strong className="text-fg">{focusedFolder.name}</strong>
              </span>
              <button
                type="button"
                onClick={() => setSearchParams({})}
                className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-fg-subtle hover:bg-fg/5 hover:text-fg"
              >
                <LuX className="h-3 w-3" /> Show all folders
              </button>
            </div>
          )}

          <div className="mt-4">
            <ChatsHeading
              label={showFolders ? "Folders" : "All sessions"}
              size="md"
              controls={Boolean(places) && !focusedFolder}
              grouping={grouping}
              sort={sort}
              onGrouping={setGrouping}
              onSort={setSort}
            />
          </div>

          {showFolders ? (
            visibleFolders.length === 0 ? (
              <p className="py-12 text-center text-sm text-fg-subtle">Nothing matches that.</p>
            ) : (
              <div className="mt-2">
                <FolderTree
                  size="md"
                  folders={visibleFolders}
                  isOpen={openFolders.isOpen}
                  onToggle={openFolders.toggle}
                  onMove={
                    focusedFolder
                      ? undefined
                      : (shown, key, to) => move(shown, key, to, existingKeys)
                  }
                  onNewChat={(f) => void startInFolder(f.path)}
                >
                  {(f) =>
                    f.sessions.length === 0 ? (
                      <p className="px-2 py-2 text-xs text-fg-faint">No chats in this folder.</p>
                    ) : (
                      <ul className="space-y-1">
                        {f.sessions.map((s) => renderRow(s, f.kind === "elsewhere"))}
                      </ul>
                    )
                  }
                </FolderTree>
              </div>
            )
          ) : matches.length === 0 ? (
            <p className="py-12 text-center text-sm text-fg-subtle">
              {sessions.length === 0 ? "No sessions yet." : "Nothing matches that."}
            </p>
          ) : (
            <ul className="mt-2 space-y-1">{matches.map((s) => renderRow(s, true))}</ul>
          )}
        </div>
      </div>

      {pendingDelete && (
        <ConfirmDialog
          title={`Delete "${pendingDelete.title}"?`}
          message="This stops it if it is running."
          confirmLabel="Delete"
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => {
            const id = pendingDelete.id;
            setPendingDelete(null);
            void onDelete(id);
          }}
        />
      )}

      {confirmBulk && (
        <ConfirmDialog
          title={`Delete ${selectedIds.size} session${selectedIds.size === 1 ? "" : "s"}?`}
          message="This stops any running sessions (and their child subagents) and permanently removes their transcripts."
          confirmLabel={`Delete ${selectedIds.size}`}
          onCancel={() => setConfirmBulk(false)}
          onConfirm={() => void performBulkDelete()}
        />
      )}
    </div>
  );
}
