import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import {
  LuChevronRight,
  LuFolder,
  LuFolderOpen,
  LuFolderSearch,
  LuFolderTree,
  LuGripVertical,
  LuHouse,
  LuList,
  LuPlus,
} from "react-icons/lu";
import type { SessionStatus } from "../api";
import type { Folder, FolderSort } from "../session-folders";
import type { Grouping } from "../use-session-folders";

/** How far a grip is pulled before it is a drag rather than a press. */
const DRAG_SLOP = 4;

function followPointer(
  start: PointerEvent<HTMLElement>,
  onMove: (ev: globalThis.PointerEvent) => void,
  onDone: (cancelled: boolean) => void,
) {
  const pointerId = start.pointerId;
  const target = start.currentTarget;
  try {
    target.setPointerCapture(pointerId);
  } catch {
    // Non-fatal if capture isn't supported in a synthetic event.
  }
  const cleanup = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", cancel);
    window.removeEventListener("keydown", esc);
    try {
      target.releasePointerCapture(pointerId);
    } catch {
      // Ignore.
    }
  };
  const move = (ev: globalThis.PointerEvent) => {
    if (ev.pointerId === pointerId) onMove(ev);
  };
  const up = (ev: globalThis.PointerEvent) => {
    if (ev.pointerId !== pointerId) return;
    cleanup();
    onDone(false);
  };
  const cancel = (ev: globalThis.PointerEvent) => {
    if (ev.pointerId !== pointerId) return;
    cleanup();
    onDone(true);
  };
  const esc = (ev: globalThis.KeyboardEvent) => {
    if (ev.key !== "Escape") return;
    cleanup();
    onDone(true);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", cancel);
  window.addEventListener("keydown", esc);
}

/**
 * Home and the projects, each a collapsible folder showing its chats — used in
 * both Sidebar and SessionsPage. Folders can be reordered by dragging the grip
 * or pressing Alt+ArrowUp / Alt+ArrowDown on the folder button.
 */
export function FolderTree<S extends { status: SessionStatus }>({
  folders,
  isOpen,
  onToggle,
  onMove,
  onNewChat,
  children,
  size = "sm",
  extra,
}: {
  folders: readonly Folder<S>[];
  isOpen: (key: string) => boolean;
  onToggle: (key: string) => void;
  onMove?: (shown: string[], key: string, to: number) => void;
  onNewChat?: (folder: Folder<S>) => void;
  children: (folder: Folder<S>) => ReactNode;
  size?: "sm" | "md";
  extra?: (folder: Folder<S>) => ReactNode;
}) {
  const id = useId();
  const heads = useRef(new Map<string, HTMLElement>());
  const toggles = useRef(new Map<string, HTMLButtonElement>());
  const [drag, setDrag] = useState<{ key: string; keys: string[]; to: number | null } | null>(null);
  const listed = drag
    ? [
        ...drag.keys.flatMap((k) => folders.filter((f) => f.key === k)),
        ...folders.filter((f) => !drag.keys.includes(f.key)),
      ]
    : folders;
  const keys = listed.map((f) => f.key);
  const drawn = useRef(keys);
  drawn.current = keys;
  const aim = useRef<(() => number) | null>(null);
  const drawnKeys = keys.join("\n");

  useLayoutEffect(() => {
    if (!aim.current) return;
    const to = aim.current();
    setDrag((d) => (d && d.to !== null && d.to !== to ? { ...d, to } : d));
  }, [drawnKeys]);

  const refocus = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (!refocus.current) return;
    const button = toggles.current.get(refocus.current);
    refocus.current = null;
    if (button && document.activeElement !== button) button.focus();
  });

  const carry = (folder: Folder<S>, e: PointerEvent<HTMLElement>) => {
    if (!onMove || e.button !== 0) return;
    e.preventDefault();
    const picked = keys;
    const at = (y: number) =>
      drawn.current.filter((k) => {
        if (k === folder.key) return false;
        const r = heads.current.get(k)?.getBoundingClientRect();
        return r !== undefined && r.top + r.height / 2 < y;
      }).length;
    const from = e.clientY;
    let y = from;
    let moved = false;
    setDrag({ key: folder.key, keys: picked, to: null });
    aim.current = () => at(y);
    followPointer(
      e,
      (ev) => {
        if (!moved && Math.abs(ev.clientY - from) < DRAG_SLOP) return;
        moved = true;
        y = ev.clientY;
        setDrag({ key: folder.key, keys: picked, to: at(y) });
      },
      (cancelled) => {
        const shown = drawn.current;
        aim.current = null;
        setDrag(null);
        if (!moved || cancelled || !shown.includes(folder.key)) return;
        const to = at(y);
        if (to === shown.indexOf(folder.key)) return;
        onMove(shown, folder.key, to);
      },
    );
  };

  const nudge = (folder: Folder<S>, e: KeyboardEvent) => {
    if (!onMove || !e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    const i = keys.indexOf(folder.key);
    const to = e.key === "ArrowUp" ? i - 1 : i + 1;
    if (to < 0 || to >= keys.length) return;
    refocus.current = folder.key;
    onMove(keys, folder.key, to);
  };

  const md = size === "md";
  const mark = <div aria-hidden className="mx-2 h-0.5 rounded-full bg-accent" />;
  let other = 0;

  return (
    <div className={md ? "space-y-1" : undefined}>
      {listed.map((f, i) => {
        const open = isOpen(f.key);
        const body = `${id}-${i}`;
        const carried = drag?.key === f.key && drag.to !== null;
        const before = drag && !carried && drag.to === other;
        if (!carried) other++;
        const running = !open && f.sessions.some((s) => s.status === "running");
        const Icon =
          f.kind === "home"
            ? LuHouse
            : f.kind === "elsewhere"
              ? LuFolderSearch
              : open
                ? LuFolderOpen
                : LuFolder;
        return (
          <div key={f.key} data-folder={f.key} className={carried ? "opacity-50" : undefined}>
            {before && mark}
            <div
              ref={(el) => {
                if (el) heads.current.set(f.key, el);
                else heads.current.delete(f.key);
              }}
              className={`group/folder flex items-center gap-1 rounded-lg ${md ? "px-2 py-1.5" : "px-1 py-0.5"} hover:bg-fg/5`}
            >
              {onMove && (
                <span
                  aria-hidden
                  title="Drag to move"
                  onPointerDown={(e) => carry(f, e)}
                  className="-ml-0.5 cursor-grab touch-none rounded p-0.5 text-fg-faint opacity-0 transition-opacity hover:text-fg-muted active:cursor-grabbing group-hover/folder:opacity-100 group-focus-within/folder:opacity-100 [@media(hover:none)]:opacity-100"
                >
                  <LuGripVertical className="h-3 w-3" />
                </span>
              )}
              <button
                type="button"
                ref={(el) => {
                  if (el) toggles.current.set(f.key, el);
                  else toggles.current.delete(f.key);
                }}
                aria-expanded={open}
                aria-controls={open ? body : undefined}
                aria-keyshortcuts={onMove ? "Alt+ArrowUp Alt+ArrowDown" : undefined}
                onClick={() => onToggle(f.key)}
                onKeyDown={(e) => nudge(f, e)}
                className={`flex min-w-0 flex-1 items-center gap-1.5 text-left ${md ? "text-sm" : "text-[13px]"} text-fg-muted hover:text-fg`}
              >
                <LuChevronRight
                  aria-hidden
                  className={`h-3 w-3 shrink-0 text-fg-faint transition-transform motion-reduce:transition-none ${open ? "rotate-90" : ""}`}
                />
                <Icon aria-hidden className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                <span className="truncate font-medium">{f.name}</span>
              </button>
              {running && (
                <span
                  className="h-2 w-2 shrink-0 rounded-full bg-accent animate-pulse"
                  title="Running chat inside"
                />
              )}
              <span
                className="shrink-0 px-1 text-[11px] tabular-nums text-fg-faint"
                aria-label={`${f.sessions.length} chat${f.sessions.length === 1 ? "" : "s"}`}
              >
                {f.sessions.length}
              </span>
              {extra?.(f)}
              {onNewChat && f.path !== null && (
                <button
                  type="button"
                  onClick={() => onNewChat(f)}
                  aria-label={`New chat in ${f.name}`}
                  title={`New chat in ${f.name}`}
                  className="shrink-0 rounded p-1 text-fg-subtle opacity-0 transition-opacity hover:text-accent focus-visible:opacity-100 group-hover/folder:opacity-100 [@media(hover:none)]:opacity-100"
                >
                  <LuPlus className="h-3 w-3" />
                </button>
              )}
            </div>
            {open && (
              <div
                id={body}
                role="group"
                aria-label={f.name}
                className={md ? "mt-1 space-y-1 pl-4" : "pl-3"}
              >
                {children(f)}
              </div>
            )}
          </div>
        );
      })}
      {drag && drag.to !== null && drag.to === other && mark}
    </div>
  );
}

const SORTS: { value: FolderSort; label: string }[] = [
  { value: "recent", label: "Latest first" },
  { value: "name", label: "By name" },
  { value: "manual", label: "Your order" },
];

export function FolderControls({
  grouping,
  sort,
  onGrouping,
  onSort,
}: {
  grouping: Grouping;
  sort: FolderSort;
  onGrouping: (grouping: Grouping) => void;
  onSort: (sort: FolderSort) => void;
}) {
  const byFolder = grouping === "folders";
  return (
    <>
      {byFolder && (
        <select
          aria-label="Order of the folders"
          value={sort}
          onChange={(e) => onSort(e.target.value as FolderSort)}
          className="cursor-pointer rounded border border-transparent bg-transparent py-0.5 pl-1 pr-1 text-[11px] text-fg-subtle outline-none hover:text-fg focus:border-line"
        >
          {SORTS.map((opt) => (
            <option key={opt.value} value={opt.value} className="bg-surface text-fg">
              {opt.label}
            </option>
          ))}
        </select>
      )}
      <button
        type="button"
        onClick={() => onGrouping(byFolder ? "list" : "folders")}
        aria-label={byFolder ? "List the chats together" : "Group the chats by folder"}
        title={byFolder ? "List the chats together" : "Group the chats by folder"}
        className="shrink-0 rounded p-1 text-fg-faint hover:bg-fg/5 hover:text-fg-muted"
      >
        {byFolder ? <LuList className="h-3.5 w-3.5" /> : <LuFolderTree className="h-3.5 w-3.5" />}
      </button>
    </>
  );
}

export function ChatsHeading({
  label,
  controls = true,
  size = "sm",
  ...props
}: {
  label: string;
  controls?: boolean;
  size?: "sm" | "md";
  grouping: Grouping;
  sort: FolderSort;
  onGrouping: (grouping: Grouping) => void;
  onSort: (sort: FolderSort) => void;
}) {
  return (
    <div className={`flex items-center gap-1 ${size === "md" ? "" : "pr-1"}`}>
      <p
        className={`mr-auto font-semibold uppercase tracking-wider text-fg-faint ${
          size === "md" ? "text-[11px]" : "px-2.5 pb-1 pt-1 text-[10px]"
        }`}
      >
        {label}
      </p>
      {controls && <FolderControls {...props} />}
    </div>
  );
}
