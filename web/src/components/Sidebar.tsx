import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ConfirmDialog } from "./Modal";
import { ThemeSwitcher } from "./ThemeSwitcher";
import { ChatsHeading, FolderTree } from "./FolderTree";
import {
  LuBookOpen,
  LuBot,
  LuChevronRight,
  LuClock,
  LuCornerDownRight,
  LuFolderKanban,
  LuGlobe,
  LuImage,
  LuKanban,
  LuMessagesSquare,
  LuPanelLeftClose,
  LuPanelLeftOpen,
  LuPin,
  LuPinOff,
  LuPlus,
  LuSettings,
  LuShield,
  LuTrash2,
} from "react-icons/lu";
import type { Session, SessionStatus } from "../api";
import {
  HOME,
  folderKeys,
  groupByFolder,
  sortFolders,
  type Places,
} from "../session-folders";
import { useFolderPrefs, useOpenFolders } from "../use-session-folders";

const STATUS_STYLE: Record<SessionStatus, string> = {
  running: "bg-accent animate-pulse",
  idle: "bg-fg-faint",
  error: "bg-danger",
  interrupted: "bg-warn",
};

const STATUS_LABEL: Record<SessionStatus, string> = {
  running: "running",
  idle: "idle",
  error: "error",
  interrupted: "interrupted — server restarted mid-run",
};

/** How many unpinned sessions the flat sidebar list shows before deferring to Sessions. */
const RECENTS_LIMIT = 12;
/** How many unpinned sessions each folder shows in the sidebar before deferring to Sessions. */
const PER_FOLDER_LIMIT = 6;

export function Sidebar({
  sessions,
  places,
  unreadNotes = 0,
  executor,
  activeId,
  view,
  hasBrowser,
  onSelect,
  onNewChat,
  onDelete,
  onRename,
  onPin,
  onOpenSettings,
  onOpenFolder,
  onNavigate,
}: {
  sessions: Session[];
  places: Places | null | undefined;
  unreadNotes?: number;
  executor: string;
  activeId: string | null;
  /** Which top-level destination is showing, so the nav can mark it. */
  view: "chat" | "sessions" | "projects" | "boards" | "docs" | "media" | "agent" | "routines" | "browser" | "audit";
  /** Whether the optional browser service is there at all. */
  hasBrowser: boolean;
  onSelect: (id: string) => void;
  /** Starts a chat in `workspace` (or the chosen agent's Home when omitted) and opens it. */
  onNewChat: (workspace?: string, agentId?: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onRename: (id: string, title: string) => Promise<void>;
  onPin: (id: string, pinned: boolean) => Promise<void>;
  onOpenSettings: () => void;
  onOpenFolder: (folderKey: string) => void;
  onNavigate: (
    to: "sessions" | "projects" | "boards" | "docs" | "media" | "agent" | "routines" | "browser" | "audit",
  ) => void;
}) {
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("sidebarCollapsed") === "true",
  );
  const toggleSidebar = () => {
    setCollapsed((value) => {
      localStorage.setItem("sidebarCollapsed", String(!value));
      return !value;
    });
  };
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const agents = places?.agents ?? [];
  const [newAgentId, setNewAgentId] = useState<string>(
    () => localStorage.getItem("defaultNewChatAgent") || "home",
  );
  const activeAgentId = agents.some((a) => a.id === newAgentId)
    ? newAgentId
    : (agents[0]?.id ?? "home");

  const startChat = async (workspace?: string, agentId?: string) => {
    if (starting) return;
    setStarting(true);
    setStartError(null);
    try {
      await onNewChat(workspace, agentId);
    } catch (e) {
      setStartError((e as Error).message);
    } finally {
      setStarting(false);
    }
  };

  // Separate top-level chats from child sub-chats (nested collapsible under their parent).
  const { topSessions, childrenByParent } = useMemo(() => {
    const byParent = new Map<string, Session[]>();
    const top: Session[] = [];
    const ids = new Set(sessions.map((s) => s.id));
    for (const s of sessions) {
      if (s.parent_id && ids.has(s.parent_id)) {
        const list = byParent.get(s.parent_id) ?? [];
        list.push(s);
        byParent.set(s.parent_id, list);
      } else {
        top.push(s);
      }
    }
    return { topSessions: top, childrenByParent: byParent };
  }, [sessions]);

  const [expandedParents, setExpandedParents] = useState<Record<string, boolean>>({});
  const activeParentId = useMemo(
    () => (activeId ? (sessions.find((s) => s.id === activeId)?.parent_id ?? null) : null),
    [sessions, activeId],
  );
  useEffect(() => {
    if (activeParentId) {
      setExpandedParents((prev) => (prev[activeParentId] ? prev : { ...prev, [activeParentId]: true }));
    }
  }, [activeParentId]);

  const pinned = topSessions.filter((s) => s.pinned);
  const recents = topSessions.filter((s) => !s.pinned);
  const shownRecents = recents.slice(0, RECENTS_LIMIT);

  const { grouping, sort, order, setGrouping, setSort, move } = useFolderPrefs();
  const existingKeys = useMemo(() => (places ? folderKeys(places) : []), [places]);
  const folders = useMemo(
    () => (places ? sortFolders(groupByFolder(recents, places), sort, order) : []),
    [places, recents, sort, order],
  );
  const openFolders = useOpenFolders("sidebarOpenFolders", (k) => k === HOME, false, existingKeys);

  // If the active chat (or its parent) lives inside a collapsed folder, expand that folder.
  const highlightId = activeParentId ?? activeId;
  const activeFolderKey = useMemo(
    () =>
      highlightId
        ? (folders.find((f) => f.sessions.some((s) => s.id === highlightId))?.key ?? null)
        : null,
    [folders, highlightId],
  );
  useEffect(() => {
    if (activeFolderKey) openFolders.set(activeFolderKey, true);
    // Only auto-open when switching to a different chat's folder.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeFolderKey]);

  const showFolders = Boolean(places) && grouping === "folders";

  const item = (s: Session, showPath = true) => {
    const kids = childrenByParent.get(s.id) ?? [];
    const expanded = Boolean(expandedParents[s.id]);
    const runningKids = kids.filter((k) => k.status === "running").length;
    return (
      <div key={s.id}>
        <SessionItem
          session={s}
          active={activeId === s.id}
          showPath={showPath}
          childCount={kids.length}
          runningChildCount={runningKids}
          childrenExpanded={expanded}
          onToggleChildren={() =>
            setExpandedParents((prev) => ({ ...prev, [s.id]: !prev[s.id] }))
          }
          onSelect={() => onSelect(s.id)}
          onRename={onRename}
          onDelete={onDelete}
          onPin={onPin}
        />
        {kids.length > 0 && expanded && (
          <div className="mb-1 ml-3 border-l border-line pl-1.5">
            {kids.map((child) => (
              <SessionItem
                key={child.id}
                session={child}
                active={activeId === child.id}
                showPath={false}
                isChild
                onSelect={() => onSelect(child.id)}
                onRename={onRename}
                onDelete={onDelete}
                onPin={onPin}
              />
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <aside
      aria-label="Sidebar"
      className={`relative flex shrink-0 flex-col overflow-hidden border-r border-line bg-surface transition-[width] duration-300 ease-in-out motion-reduce:transition-none ${collapsed ? "w-12" : "w-64"}`}
    >
      <button
        type="button"
        onClick={toggleSidebar}
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        aria-expanded={!collapsed}
        aria-controls="sidebar-content"
        className="absolute right-2 top-3 z-10 grid h-8 w-8 place-items-center rounded-lg text-fg-subtle transition-colors hover:bg-canvas hover:text-fg focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
      >
        {collapsed ? <LuPanelLeftOpen size={18} /> : <LuPanelLeftClose size={18} />}
      </button>
      <div
        id="sidebar-content"
        className={`min-h-0 w-64 flex-1 flex-col ${collapsed ? "hidden" : "flex"}`}
      >
        <div className="flex items-center gap-2 pb-3 pl-3 pr-12 pt-4">
          <img
            src="/logo-192.png"
            alt=""
            className="h-6 w-6 shrink-0 object-contain"
            draggable={false}
          />
          <h1 className="text-sm font-semibold tracking-tight text-fg">Pythagoras</h1>
          <span
            className="ml-auto text-[10px] uppercase tracking-wider text-fg-faint"
            title="How sessions are executed"
          >
            {executor}
          </span>
        </div>

        {/* Destinations, above the session lists. */}
        <nav className="px-2 pb-2">
          <div className="flex items-center gap-1">
            <div className="min-w-0 flex-1">
              <NavItem
                icon={<LuPlus />}
                label="New"
                onClick={() => void startChat(undefined, agents.length > 1 ? activeAgentId : undefined)}
                active={starting}
              />
            </div>
            {agents.length > 1 && (
              <select
                aria-label="Agent for new chats"
                title="Agent for new chats"
                value={activeAgentId}
                onChange={(e) => {
                  setNewAgentId(e.target.value);
                  localStorage.setItem("defaultNewChatAgent", e.target.value);
                }}
                className="max-w-[6.5rem] truncate rounded-lg border border-line bg-raised/60 px-1.5 py-1 text-[11px] text-fg-muted outline-none focus:border-accent/60"
              >
                {agents.map((a) => (
                  <option key={a.id} value={a.id} className="bg-surface text-fg">
                    {a.name}
                  </option>
                ))}
              </select>
            )}
          </div>
          <NavItem
            icon={<LuMessagesSquare />}
            label="Sessions"
            onClick={() => onNavigate("sessions")}
            active={view === "sessions"}
          />
          <NavItem
            icon={<LuFolderKanban />}
            label="Projects"
            onClick={() => onNavigate("projects")}
            active={view === "projects"}
          />
          <NavItem
            icon={<LuKanban />}
            label="Boards"
            onClick={() => onNavigate("boards")}
            active={view === "boards"}
          />
          <NavItem
            icon={<LuBookOpen />}
            label="Docs"
            onClick={() => onNavigate("docs")}
            active={view === "docs"}
          />
          <NavItem
            icon={<LuImage />}
            label="Media"
            onClick={() => onNavigate("media")}
            active={view === "media"}
          />
          <NavItem
            icon={<LuBot />}
            label={agents.length > 1 ? "Agents" : "Agent"}
            badge={unreadNotes > 0 ? unreadNotes : undefined}
            onClick={() => onNavigate("agent")}
            active={view === "agent"}
          />
          <NavItem
            icon={<LuClock />}
            label="Routines"
            onClick={() => onNavigate("routines")}
            active={view === "routines"}
          />
          {hasBrowser && (
            <NavItem
              icon={<LuGlobe />}
              label="Browser"
              onClick={() => onNavigate("browser")}
              active={view === "browser"}
            />
          )}
          <NavItem
            icon={<LuShield />}
            label="Audit"
            onClick={() => onNavigate("audit")}
            active={view === "audit"}
          />

          {startError && <p className="px-2.5 pt-1 text-xs text-danger">{startError}</p>}
        </nav>

        <div className="flex-1 overflow-y-auto px-2 pb-2">
          {pinned.length > 0 && (
            <>
              <Divider />
              <GroupLabel>Pinned</GroupLabel>
              {pinned.map((s) => item(s, true))}
            </>
          )}

          {showFolders ? (
            <>
              <Divider />
              <ChatsHeading
                label="Folders"
                grouping={grouping}
                sort={sort}
                onGrouping={setGrouping}
                onSort={setSort}
              />
              <FolderTree
                folders={folders}
                isOpen={openFolders.isOpen}
                onToggle={openFolders.toggle}
                onMove={(shown, key, to) => move(shown, key, to, existingKeys)}
                onNewChat={(f) => {
                  if (f.path !== null) {
                    const matchedAgent = agents.find((a) => a.home === f.path);
                    void startChat(
                      f.path,
                      matchedAgent?.id ?? (agents.length > 1 ? activeAgentId : undefined),
                    );
                  }
                }}
              >
                {(f) => {
                  const shown = f.sessions.slice(0, PER_FOLDER_LIMIT);
                  if (shown.length === 0) {
                    return (
                      <p className="px-2 py-1 text-[11px] text-fg-faint">No chats yet.</p>
                    );
                  }
                  return (
                    <>
                      {shown.map((s) => item(s, f.kind === "elsewhere"))}
                      {f.sessions.length > shown.length && (
                        <button
                          type="button"
                          onClick={() => onOpenFolder(f.key)}
                          className="mt-0.5 w-full rounded-lg px-2 py-1 text-left text-xs text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
                        >
                          {f.sessions.length - shown.length} more…
                        </button>
                      )}
                    </>
                  );
                }}
              </FolderTree>
            </>
          ) : (
            <>
              {sessions.length === 0 && (
                <p className="px-2 py-4 text-xs text-fg-subtle">No sessions yet.</p>
              )}
              {shownRecents.length > 0 && (
                <>
                  <Divider />
                  <ChatsHeading
                    label="Recents"
                    controls={Boolean(places)}
                    grouping={grouping}
                    sort={sort}
                    onGrouping={setGrouping}
                    onSort={setSort}
                  />
                  {shownRecents.map((s) => item(s, true))}
                  {recents.length > shownRecents.length && (
                    <button
                      type="button"
                      onClick={() => onNavigate("sessions")}
                      className="mt-1 w-full rounded-lg px-2 py-1.5 text-left text-xs text-fg-subtle hover:bg-fg/5 hover:text-fg-muted"
                    >
                      {recents.length - shownRecents.length} more…
                    </button>
                  )}
                </>
              )}
            </>
          )}
        </div>

        <div className="border-t border-line p-2">
          <div className="flex items-center gap-1">
            <div className="min-w-0 flex-1">
              <NavItem
                icon={<LuSettings />}
                label="Settings"
                onClick={onOpenSettings}
                active={false}
              />
            </div>
            <ThemeSwitcher />
          </div>
        </div>
      </div>
    </aside>
  );
}

const Divider = () => <div className="my-2 h-px bg-line" />;

const GroupLabel = ({ children }: { children: ReactNode }) => (
  <p className="px-2.5 pb-1 pt-1 text-[10px] font-semibold uppercase tracking-wider text-fg-faint">
    {children}
  </p>
);

function NavItem({
  icon,
  label,
  badge,
  active,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  badge?: number;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`group relative flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-sm transition ${
        active ? "bg-fg/[0.07] text-fg" : "text-fg-muted hover:bg-fg/5 hover:text-fg"
      }`}
    >
      <span
        className={`absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-r-full bg-accent transition-opacity ${
          active ? "opacity-100" : "opacity-0"
        }`}
      />
      <span
        className={`shrink-0 transition-colors ${active ? "text-accent" : "text-fg-faint group-hover:text-fg-subtle"}`}
      >
        {icon}
      </span>
      <span className="truncate">{label}</span>
      {badge !== undefined && badge > 0 && (
        <span className="ml-auto rounded-full bg-accent px-1.5 text-[10px] font-semibold text-canvas">
          {badge}
        </span>
      )}
    </button>
  );
}

function SessionItem({
  session: s,
  active,
  showPath,
  isChild = false,
  childCount = 0,
  runningChildCount = 0,
  childrenExpanded = false,
  onToggleChildren,
  onSelect,
  onRename,
  onDelete,
  onPin,
}: {
  session: Session;
  active: boolean;
  showPath: boolean;
  isChild?: boolean;
  childCount?: number;
  runningChildCount?: number;
  childrenExpanded?: boolean;
  onToggleChildren?: () => void;
  onSelect: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onPin: (id: string, pinned: boolean) => Promise<void>;
}) {
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState(s.title);

  const commitRename = () => {
    const trimmed = draftTitle.trim();
    setEditing(false);
    if (trimmed && trimmed !== s.title) {
      void onRename(s.id, trimmed);
    } else {
      setDraftTitle(s.title);
    }
  };

  return (
    <>
      <div
        onClick={onSelect}
        className={`group mb-0.5 cursor-pointer rounded-lg px-2.5 py-1.5 transition ${
          active ? "bg-fg/[0.07]" : "hover:bg-fg/5"
        }`}
      >
        <div className="flex items-center gap-2">
          {isChild && (
            <LuCornerDownRight aria-hidden className="h-3 w-3 shrink-0 text-fg-faint" />
          )}
          <span
            className={`h-2 w-2 shrink-0 rounded-full ${STATUS_STYLE[s.status]}`}
            title={STATUS_LABEL[s.status]}
          />
          {editing ? (
            <input
              autoFocus
              value={draftTitle}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => setDraftTitle(e.target.value)}
              onBlur={commitRename}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitRename();
                } else if (e.key === "Escape") {
                  setDraftTitle(s.title);
                  setEditing(false);
                }
              }}
              className="min-w-0 flex-1 rounded bg-raised px-1.5 py-0.5 text-sm text-fg outline-none ring-1 ring-accent/50"
            />
          ) : (
            <span
              className={`truncate ${isChild ? "text-xs text-fg-muted" : "text-sm text-fg"}`}
              onDoubleClick={(e) => {
                e.stopPropagation();
                setDraftTitle(s.title);
                setEditing(true);
              }}
            >
              {s.title}
            </span>
          )}

          <div className="ml-auto hidden shrink-0 items-center gap-0.5 group-hover:flex">
            {!isChild && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  void onPin(s.id, !s.pinned);
                }}
                className="rounded p-1 text-fg-subtle hover:text-accent"
                title={s.pinned ? "Unpin" : "Pin"}
              >
                {s.pinned ? <LuPinOff className="h-3 w-3" /> : <LuPin className="h-3 w-3" />}
              </button>
            )}
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setConfirmingDelete(true);
              }}
              className="rounded p-1 text-fg-subtle hover:text-danger"
              title="Delete session"
            >
              <LuTrash2 className="h-3 w-3" />
            </button>
          </div>
        </div>
        {childCount > 0 && onToggleChildren && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onToggleChildren();
            }}
            className="mt-0.5 flex items-center gap-1 pl-4 text-[10px] text-fg-subtle hover:text-fg"
          >
            <LuChevronRight
              aria-hidden
              className={`h-2.5 w-2.5 transition-transform ${childrenExpanded ? "rotate-90" : ""}`}
            />
            <span>
              {childCount} sub-chat{childCount === 1 ? "" : "s"}
            </span>
            {runningChildCount > 0 && (
              <span className="rounded-full bg-accent/15 px-1.5 text-[9px] font-medium text-accent">
                {runningChildCount} running
              </span>
            )}
          </button>
        )}
        {showPath && (
          <div
            className="truncate pl-4 text-left font-mono text-[10px] text-fg-subtle [direction:rtl]"
            title={s.workspace}
          >
            <bdi>{s.workspace}</bdi>
          </div>
        )}
      </div>

      {confirmingDelete && (
        <ConfirmDialog
          title={`Delete "${s.title}"?`}
          message="This stops it if it is running."
          confirmLabel="Delete"
          onCancel={() => setConfirmingDelete(false)}
          onConfirm={() => {
            setConfirmingDelete(false);
            void onDelete(s.id);
          }}
        />
      )}
    </>
  );
}
