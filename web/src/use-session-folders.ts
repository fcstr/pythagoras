import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { api } from "./api";
import {
  moveFolder,
  readFolderOrder,
  readFolderSort,
  readOpenFolders,
  type FolderSort,
  type Places,
} from "./session-folders";

const storage = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key: string, value: string): void {
    try {
      localStorage.setItem(key, value);
    } catch {
      // Private browsing / quota errors are non-fatal for UI prefs.
    }
  },
};

function pollWhileVisible(fn: () => void, ms: number): () => void {
  let timer: ReturnType<typeof setInterval> | null = null;
  const start = () => {
    if (timer !== null) return;
    timer = setInterval(fn, ms);
  };
  const stop = () => {
    if (timer === null) return;
    clearInterval(timer);
    timer = null;
  };
  const onVis = () => {
    if (document.visibilityState === "visible") {
      fn();
      start();
    } else {
      stop();
    }
  };
  if (document.visibilityState === "visible") start();
  document.addEventListener("visibilitychange", onVis);
  return () => {
    stop();
    document.removeEventListener("visibilitychange", onVis);
  };
}

/**
 * How chats are listed — grouped by folder, or as a flat list with pinned
 * first — and how folders are ordered. Shared between Sidebar and SessionsPage
 * so moving a folder in one immediately updates the other.
 */
export type Grouping = "folders" | "list";

type Prefs = { grouping: Grouping; sort: FolderSort; order: string[] };

const read = (): Prefs => ({
  grouping: storage.get("sessionGrouping") === "list" ? "list" : "folders",
  sort: readFolderSort(storage.get("folderSort")),
  order: readFolderOrder(storage.get("folderOrder")),
});

let prefs = read();
const listeners = new Set<() => void>();

function change(next: Partial<Prefs>) {
  prefs = { ...prefs, ...next };
  if (next.grouping) storage.set("sessionGrouping", next.grouping);
  if (next.sort) storage.set("folderSort", next.sort);
  if (next.order) storage.set("folderOrder", JSON.stringify(next.order));
  for (const heard of listeners) heard();
}

const subscribe = (heard: () => void) => {
  listeners.add(heard);
  return () => listeners.delete(heard);
};

export function useFolderPrefs() {
  const now = useSyncExternalStore(subscribe, () => prefs);
  return {
    ...now,
    setGrouping: (grouping: Grouping) => change({ grouping }),
    setSort: (sort: FolderSort) => change({ sort }),
    move: (shown: readonly string[], key: string, to: number, existing: readonly string[]) =>
      change({
        sort: "manual",
        order: moveFolder(
          shown,
          key,
          to,
          prefs.order.filter((k) => existing.includes(k)),
        ),
      }),
  };
}

/**
 * Which folders are open in one view (`key` in localStorage).
 */
export function useOpenFolders(
  key: string,
  byDefault: (folder: string) => boolean,
  searching = false,
  present?: readonly string[],
) {
  const [chosen, setChosen] = useState(() => readOpenFolders(storage.get(key)));
  const [shutWhileSearching, setShut] = useState<ReadonlySet<string>>(() => new Set());
  useEffect(() => {
    if (!searching) setShut((prev) => (prev.size ? new Set() : prev));
  }, [searching]);
  const kept = (folder: string) => chosen[folder] ?? byDefault(folder);
  const isOpen = (folder: string) => (searching ? !shutWhileSearching.has(folder) : kept(folder));
  const set = (folder: string, open: boolean) =>
    setChosen((prev) => {
      if (prev[folder] === open) return prev;
      const pruned = present?.length
        ? Object.fromEntries(Object.entries(prev).filter(([k]) => present.includes(k)))
        : prev;
      const next = { ...pruned, [folder]: open };
      storage.set(key, JSON.stringify(next));
      return next;
    });
  const toggle = (folder: string) => {
    if (!searching) return set(folder, !kept(folder));
    setShut((prev) => {
      const next = new Set(prev);
      if (!next.delete(folder)) next.add(folder);
      return next;
    });
  };
  return { isOpen, set, toggle };
}

function knownPlaces(): Places | undefined {
  try {
    const p = JSON.parse(storage.get("knownPlaces") ?? "") as {
      home?: unknown;
      agents?: unknown;
      projects?: unknown;
    };
    if (typeof p?.home !== "string" || !Array.isArray(p.projects)) return undefined;
    const projects = p.projects.filter(
      (x): x is { name: string; path: string } =>
        typeof x?.name === "string" && typeof x?.path === "string" && x.path !== "",
    );
    const agents = Array.isArray(p.agents)
      ? p.agents.filter(
          (a): a is { id: string; name: string; home: string; first: boolean } =>
            typeof a?.id === "string" &&
            typeof a?.name === "string" &&
            typeof a?.home === "string" &&
            a.home !== "",
        )
      : undefined;
    return { home: p.home, agents, projects };
  } catch {
    return undefined;
  }
}

/**
 * Where Home is, which agents exist, and what projects exist, for grouping chats by folder.
 */
export function usePlaces(sessions: readonly { id: string; workspace: string }[], ready = true) {
  const [places, setPlaces] = useState<Places | null | undefined>(knownPlaces);
  const asked = useRef(0);
  const load = useCallback(() => {
    const n = ++asked.current;
    api.places().then(
      (r) => {
        if (n !== asked.current) return;
        const now: Places = {
          home: typeof r.home === "string" ? r.home : "",
          agents: Array.isArray(r.agents)
            ? r.agents.map((a) => ({
                id: a.id,
                name: a.name,
                home: a.home,
                first: Boolean(a.first),
              }))
            : undefined,
          projects: (Array.isArray(r.projects) ? r.projects : []).map((p) => ({
            name: p.name,
            path: p.path,
          })),
        };
        storage.set("knownPlaces", JSON.stringify(now));
        setPlaces(now);
      },
      () => n === asked.current && setPlaces((known) => known ?? null),
    );
  }, []);
  const chats = useMemo(() => sessions.map((s) => `${s.id}:${s.workspace}`).join("|"), [sessions]);
  useEffect(() => {
    if (ready) load();
  }, [load, chats, ready]);
  useEffect(() => (ready ? pollWhileVisible(load, 30_000) : undefined), [load, ready]);
  return { places, reload: load };
}
