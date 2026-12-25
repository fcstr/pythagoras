import { appendLiveEvent, resetLiveEvents } from "./live-events";
import { useCallback, useEffect, useRef, useState } from "react";
import { LuMenu, LuX } from "react-icons/lu";
import { Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api, type AuthStatus, type PortalEvent, type Session, type SessionStatus } from "./api";
import { Sidebar } from "./components/Sidebar";
import { Chat } from "./components/Chat";
import { Login } from "./components/Login";
import { ConfigModal, type Tab } from "./components/ConfigModal";
import { ExtensionDialog, type UiRequest } from "./components/ExtensionDialog";
import { SessionsPage } from "./components/SessionsPage";
import { ProjectsPage } from "./components/ProjectsPage";
import { BoardsPage } from "./components/BoardsPage";
import { DocsPage } from "./components/DocsPage";
import { MediaPage } from "./components/MediaPage";
import { AgentPage } from "./components/AgentPage";
import { RoutinesPage } from "./components/RoutinesPage";
import { AuditPage } from "./components/AuditPanel";
import { BrowserPage } from "./components/BrowserPage";
import { ThemeSwitcher } from "./components/ThemeSwitcher";
import { UpdateToast } from "./components/UpdateToast";
import { usePlaces } from "./use-session-folders";

// Legacy routes ("session", "global") still resolve — old links stay valid.
const LEGACY_TABS: Record<string, Tab> = { session: "general", global: "general" };

export default function App() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [authFailed, setAuthFailed] = useState(false);

  useEffect(() => {
    api
      .authStatus()
      .then((s) => setAuth(s))
      .catch(() => setAuthFailed(true));
  }, []);

  if (auth === null && !authFailed) {
    return (
      <div className="flex h-[100dvh] items-center justify-center text-sm text-fg-subtle">
        Loading…
      </div>
    );
  }
  if (!auth?.authed) {
    return (
      <>
        <div className="fixed right-4 top-4 z-10">
          <ThemeSwitcher />
        </div>
        <Login
          status={auth}
          onSuccess={() =>
            setAuth((prev) => ({
              authRequired: prev?.authRequired ?? true,
              authed: true,
              mode: "password",
              needsSetup: false,
            }))
          }
        />
      </>
    );
  }

  // Every meaningful view has a URL: a session, and its settings tabs. Deep
  // links and the back button work, and the server's SPA fallback serves them.
  return (
    <Routes>
      <Route path="/" element={<Shell />} />
      <Route path="/sessions" element={<Shell view="sessions" />} />
      <Route path="/projects" element={<Shell view="projects" />} />
      <Route path="/boards" element={<Shell view="boards" />} />
      <Route path="/docs" element={<Shell view="docs" />} />
      <Route path="/media" element={<Shell view="media" />} />
      <Route path="/agent" element={<Shell view="agent" />} />
      <Route path="/routines" element={<Shell view="routines" />} />
      <Route path="/browser" element={<Shell view="browser" />} />
      <Route path="/audit" element={<Shell view="audit" />} />
      <Route path="/s/:sessionId" element={<Shell />} />
      <Route path="/s/:sessionId/settings" element={<Shell settings />} />
      <Route path="/s/:sessionId/settings/:tab" element={<Shell settings />} />
      <Route path="/settings" element={<Shell settings />} />
      <Route path="/settings/:tab" element={<Shell settings />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

function Shell({
  settings = false,
  view = "chat",
}: {
  settings?: boolean;
  view?: "chat" | "sessions" | "projects" | "boards" | "docs" | "media" | "agent" | "routines" | "browser" | "audit";
}) {
  const { sessionId, tab } = useParams<{ sessionId?: string; tab?: string }>();
  const navigate = useNavigate();

  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionsAsked, setSessionsAsked] = useState(false);
  // The task list deliberately excludes agent and routine sessions, but their
  // URLs still have to open — the Agent and Routines pages link straight to
  // them, and without this those links landed on the empty state.
  const [other, setOther] = useState<Session | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileMenuOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [mobileMenuOpen]);
  const [executor, setExecutor] = useState("host");
  // Asked once: the browser is optional, and the answer only changes when
  // somebody starts or stops a container.
  const [hasBrowser, setHasBrowser] = useState(false);
  const [events, setEvents] = useState<PortalEvent[]>([]);
  /** Whether anything older than what we hold is still on the server. */
  const [moreBefore, setMoreBefore] = useState(false);
  const [loadingBefore, setLoadingBefore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<{
    kind: "reconnecting" | "disconnected";
    message: string;
  } | null>(null);
  const [uiQueue, setUiQueue] = useState<UiRequest[]>([]);
  const [unreadNotes, setUnreadNotes] = useState(0);
  const esRef = useRef<EventSource | null>(null);
  const retryStreamRef = useRef<(() => void) | null>(null);
  const activeIdRef = useRef<string | null>(null);
  activeIdRef.current = sessionId ?? null;
  const loadingBeforeRef = useRef(false);
  const eventsRef = useRef<PortalEvent[]>(events);
  eventsRef.current = events;

  const { places, reload: reloadPlaces } = usePlaces(sessions, sessionsAsked);

  const refreshUnread = useCallback(() => {
    api
      .agents()
      .then((r) => setUnreadNotes(r.agents.reduce((sum, a) => sum + (a.unreadNotes || 0), 0)))
      .catch(() => {});
  }, []);

  const refreshSessions = useCallback(async () => {
    const r = await api.sessions();
    setSessions(r.sessions);
    setSessionsAsked(true);
    setExecutor(r.executor);
    return r.sessions;
  }, []);

  /** Starts a chat in `workspace` (or the agent's Home when omitted) and opens it. */
  const startChat = useCallback(
    async (workspace?: string, agentId?: string) => {
      const s = await api.createSession(workspace, undefined, agentId);
      await refreshSessions();
      navigate(`/s/${s.id}`);
    },
    [refreshSessions, navigate],
  );

  useEffect(() => {
    refreshSessions()
      .then((list) => {
        // Landing on "/" opens the most recent session — but only "/". The
        // Sessions, Projects, and Agent pages have no sessionId either, and
        // without the view check they were redirected away on load.
        if (!sessionId && !settings && view === "chat" && list[0]) {
          navigate(`/s/${list[0].id}`, { replace: true });
        }
      })
      .catch((e) => {
        setSessionsAsked(true);
        setError(String(e));
      });
    refreshUnread();
    api
      .browser()
      .then((b) => setHasBrowser(b.running || b.sessions.length > 0 || b.routines.length > 0))
      .catch(() => setHasBrowser(false));
    const t = setInterval(() => {
      refreshSessions().catch(() => {});
      refreshUnread();
    }, 5000);
    return () => clearInterval(t);
  }, [refreshSessions, refreshUnread, sessionId, settings, view, navigate]);

  // Replay-then-tail for whichever session is in the URL.
  useEffect(() => {
    esRef.current?.close();
    retryStreamRef.current = null;
    loadingBeforeRef.current = false;
    setLoadingBefore(false);
    setEvents([]);
    setMoreBefore(false);
    setUiQueue([]);
    setStreamError(null);
    if (!sessionId) return;

    const SSE_BACKOFF_MS = [2000, 4000, 8000, 15000];
    const SSE_MAX_RETRIES = 8;
    let cancelled = false;
    let seq = 0;
    let hadError = false;
    let retryAttempt = 0;
    let retryTimer: number | null = null;

    const clearRetryTimer = () => {
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const connect = () => {
      if (cancelled) return;
      clearRetryTimer();
      const es = new EventSource(`/api/sessions/${sessionId}/events?since=${seq}`);
      esRef.current = es;
      es.onopen = () => {
        if (cancelled || esRef.current !== es) return;
        retryAttempt = 0;
        setStreamError(null);
        if (hadError) {
          hadError = false;
          window.dispatchEvent(new Event("pythagoras-reconnected"));
        }
      };
      es.addEventListener("live-reset", () => setEvents(resetLiveEvents));
      es.onmessage = (m) => {
        let ev: PortalEvent;
        try {
          ev = JSON.parse(m.data) as PortalEvent;
        } catch (err) {
          console.warn("Ignoring malformed session SSE frame:", err);
          return;
        }
        // Live edit/delete/queue mutations prune removed stored events in place.
        if (ev.type === "portal_events_removed") {
          const { from, to } = ev.payload as { from?: number; to?: number | null };
          if (typeof from === "number") {
            setEvents((prev) =>
              prev.filter((item) => {
                if (item.seq <= 0) return true;
                if (item.seq < from) return true;
                if (typeof to === "number" && item.seq >= to) return true;
                return false;
              })
            );
          }
          return;
        }
        // Live-only events (dialogs) use a negative seq and must not move the
        // resume cursor, or reconnecting would skip real history.
        if (ev.seq > 0) seq = ev.seq;
        setEvents((prev) => appendLiveEvent(prev, ev));
        // Applied straight from the event, not by re-fetching: the round trip
        // is what made the Stop button appear a beat late, or not at all when
        // the reply came back before the list did.
        if (ev.type === "portal_status") {
          const status = (ev.payload as { status?: SessionStatus }).status;
          if (status) {
            setSessions((prev) =>
              prev.map((s) => (s.id === sessionId ? { ...s, status } : s)),
            );
            // An agent or routine session is not in that list at all — it is
            // fetched once, on its own. Without this it kept whatever status
            // the fetch happened to catch, so a chat either never started
            // working or never stopped, and the activity line ran forever.
            setOther((prev) => (prev?.id === sessionId ? { ...prev, status } : prev));
          }
          refreshSessions().catch(() => {});
        }
        // Dialogs an extension is blocking on. notify/setStatus/setWidget are
        // one-way and must not open a modal.
        if (ev.type === "extension_ui_request") {
          const req = ev.payload as UiRequest;
          if (["select", "confirm", "input", "editor"].includes(req.method)) {
            setUiQueue((q) => (q.some((x) => x.id === req.id) ? q : [...q, req]));
          }
        }
        if (ev.type === "extension_ui_cancel") {
          const id = (ev.payload as { id: string }).id;
          setUiQueue((q) => q.filter((x) => x.id !== id));
        }
      };
      es.addEventListener("caught-up", () => {
        // Only now do we know where the replayed window starts, and therefore
        // whether the conversation continues above it.
        setEvents((prev) => {
          const oldest = prev.find((e) => e.seq > 0)?.seq;
          if (oldest === undefined) return prev;
          api
            .olderEvents(sessionId, oldest, 1)
            .then((r) => setMoreBefore(r.events.length > 0))
            .catch(() => {});
          return prev;
        });
      });
      es.onerror = () => {
        if (cancelled || esRef.current !== es) return;
        hadError = true;
        es.close();
        retryAttempt += 1;
        void (async () => {
          try {
            const probe = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
            if (cancelled || esRef.current !== es) return;
            if (probe.status === 401 || probe.status === 403) {
              setStreamError({
                kind: "disconnected",
                message: "Session authentication expired. Sign in again or reload.",
              });
              return;
            }
            if (probe.status === 404) {
              setStreamError({
                kind: "disconnected",
                message: "This session no longer exists.",
              });
              return;
            }
          } catch {
            // Network offline or unreachable; fall through to exponential backoff.
            if (cancelled || esRef.current !== es) return;
          }

          if (retryAttempt >= SSE_MAX_RETRIES) {
            setStreamError({
              kind: "disconnected",
              message: "Disconnected from live session stream.",
            });
            return;
          }
          if (retryAttempt >= 2) {
            setStreamError({
              kind: "reconnecting",
              message: "Connection to live session interrupted. Reconnecting…",
            });
          }
          const delay = SSE_BACKOFF_MS[Math.min(retryAttempt - 1, SSE_BACKOFF_MS.length - 1)];
          clearRetryTimer();
          retryTimer = window.setTimeout(connect, delay);
        })();
      };
    };

    retryStreamRef.current = () => {
      if (cancelled) return;
      clearRetryTimer();
      retryAttempt = 0;
      setStreamError(null);
      esRef.current?.close();
      connect();
    };

    connect();
    return () => {
      cancelled = true;
      clearRetryTimer();
      retryStreamRef.current = null;
      esRef.current?.close();
    };
  }, [sessionId, refreshSessions]);

  const listed = sessions.find((s) => s.id === sessionId) ?? null;

  useEffect(() => {
    if (!sessionId || listed) return setOther(null);
    let cancelled = false;
    const load = () =>
      api
        .session(sessionId)
        .then((s) => !cancelled && setOther(s))
        .catch(() => !cancelled && setOther(null));
    load();
    // The same five seconds the task list gets. Events keep this current
    // between ticks; the poll is what stops a dropped one from stranding the
    // session on a status it left long ago.
    const t = setInterval(load, 5000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [sessionId, listed]);

  const active = listed ?? (other?.id === sessionId ? other : null);

  const sidebarNode = (
    <Sidebar
      sessions={sessions}
      places={places}
      unreadNotes={unreadNotes}
      executor={executor}
      activeId={sessionId ?? null}
      view={view}
      hasBrowser={hasBrowser}
      onNavigate={(to) => {
        setMobileMenuOpen(false);
        navigate(`/${to}`);
      }}
      onOpenFolder={(key) => {
        setMobileMenuOpen(false);
        navigate(`/sessions?folder=${encodeURIComponent(key)}`);
      }}
      onSelect={(id) => {
        setMobileMenuOpen(false);
        navigate(`/s/${id}`);
      }}
      onNewChat={async (ws, agentId) => {
        setMobileMenuOpen(false);
        await startChat(ws, agentId);
      }}
      onDelete={async (id) => {
        try {
          await api.deleteSession(id);
          const list = await refreshSessions();
          if (sessionId === id) navigate(list[0] ? `/s/${list[0].id}` : "/", { replace: true });
        } catch (e) {
          setError(String(e));
        }
      }}
      onRename={async (id, title) => {
        try {
          await api.renameSession(id, title);
          refreshSessions().catch(() => {});
        } catch (e) {
          setError(String(e));
        }
      }}
      onPin={async (id, pinned) => {
        try {
          await api.pinSession(id, pinned);
          refreshSessions().catch(() => {});
        } catch (e) {
          setError(String(e));
        }
      }}
      onOpenSettings={() => {
        setMobileMenuOpen(false);
        navigate(sessionId ? `/s/${sessionId}/settings/general` : "/settings/general");
      }}
    />
  );

  return (
    <div className="flex h-[100dvh] bg-canvas">
      {/* Desktop sidebar */}
      <div className="hidden md:flex">{sidebarNode}</div>

      {/* Mobile slide-over sidebar drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-canvas/75 backdrop-blur-xs"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div className="relative z-10 flex h-full max-w-[85vw] shadow-pop">
            {sidebarNode}
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="Close navigation menu"
              className="absolute right-2 top-3 z-20 grid h-8 w-8 place-items-center rounded-lg bg-surface/90 text-fg-muted hover:text-fg"
            >
              <LuX className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Compact mobile top navigation bar */}
        <div className="flex shrink-0 items-center gap-2 border-b border-line bg-surface px-3 py-2 md:hidden">
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="Open navigation menu"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-fg-muted transition hover:bg-fg/10 hover:text-fg"
          >
            <LuMenu className="h-4 w-4" />
          </button>
          <img src="/logo-192.png" alt="" className="h-5 w-5 shrink-0 object-contain" />
          <span className="truncate text-sm font-medium text-fg">
            {view === "chat" && active ? active.title : "Pythagoras"}
          </span>
          <div className="ml-auto">
            <ThemeSwitcher />
          </div>
        </div>
        {error && <div className="bg-danger/10 px-4 py-2 text-sm text-danger">{error}</div>}
        {streamError && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 bg-danger/10 px-4 py-2 text-sm text-danger"
          >
            <span>{streamError.message}</span>
            <button
              type="button"
              onClick={() => retryStreamRef.current?.()}
              className="shrink-0 rounded-md border border-danger/30 bg-danger/10 px-2.5 py-1 text-xs font-medium text-danger transition hover:bg-danger/20"
            >
              Retry
            </button>
          </div>
        )}
        {view === "sessions" ? (
          <SessionsPage
            sessions={sessions}
            places={places}
            onSelect={(id) => navigate(`/s/${id}`)}
            onNewChat={startChat}
            onDelete={async (id) => {
              await api.deleteSession(id);
              await refreshSessions();
              reloadPlaces();
            }}
            onBulkDelete={async (ids) => {
              const r = await api.bulkDeleteSessions(ids);
              await refreshSessions();
              reloadPlaces();
              if (sessionId && r.deleted.includes(sessionId)) navigate("/sessions");
            }}
            onPin={async (id, pinned) => {
              await api.pinSession(id, pinned);
              refreshSessions();
            }}
          />
        ) : view === "projects" ? (
          <ProjectsPage
            sessions={sessions}
            agents={places?.agents}
            onOpenChat={(id) => navigate(`/s/${id}`)}
            onNewChat={(workspace, agentId) => startChat(workspace, agentId)}
            onChanged={() => {
              refreshSessions().catch(() => {});
              reloadPlaces();
            }}
          />
        ) : view === "boards" ? (
          <BoardsPage
            places={places}
            onOpenSession={(id) => {
              refreshSessions().catch(() => {});
              navigate(`/s/${id}`);
            }}
          />
        ) : view === "docs" ? (
          <DocsPage />
        ) : view === "media" ? (
          <MediaPage onOpenSettings={() => navigate("/settings/media")} />
        ) : view === "agent" ? (
          <AgentPage
            onSelect={(id) => navigate(`/s/${id}`)}
            onAgentsChanged={() => {
              reloadPlaces();
              refreshUnread();
              refreshSessions().catch(() => {});
            }}
          />
        ) : view === "routines" ? (
          <RoutinesPage onOpenSession={(id) => navigate(`/s/${id}`)} />
        ) : view === "browser" ? (
          <BrowserPage onOpenSession={(id) => navigate(`/s/${id}`)} />
        ) : view === "audit" ? (
          <AuditPage />
        ) : active ? (
          <Chat
            session={active}
            parentSession={
              active.parent_id ? (sessions.find((s) => s.id === active.parent_id) ?? null) : null
            }
            agents={places?.agents}
            events={events}
            onOpenSession={(id) => navigate(`/s/${id}`)}
            onOpenBoard={(boardId) =>
              navigate(boardId ? `/boards?board=${encodeURIComponent(boardId)}` : "/boards")
            }
            hasEarlier={moreBefore}
            loadingEarlier={loadingBefore}
            onLoadEarlier={async () => {
              const targetSessionId = active.id;
              const oldest = eventsRef.current.find((e) => e.seq > 0)?.seq;
              if (!oldest || loadingBeforeRef.current) return false;
              loadingBeforeRef.current = true;
              setLoadingBefore(true);
              try {
                const r = await api.olderEvents(targetSessionId, oldest);
                if (activeIdRef.current !== targetSessionId) return false;
                setMoreBefore(r.more);
                if (r.events.length === 0) return false;
                const currentSeqs = new Set(
                  eventsRef.current.filter((e) => e.seq > 0).map((e) => e.seq),
                );
                const hasNew = r.events.some((e) => e.seq <= 0 || !currentSeqs.has(e.seq));
                setEvents((prev) => {
                  const existingSeqs = new Set(prev.filter((e) => e.seq > 0).map((e) => e.seq));
                  const fresh = r.events.filter((e) => e.seq <= 0 || !existingSeqs.has(e.seq));
                  if (fresh.length === 0) return prev;
                  return [...fresh, ...prev];
                });
                return hasNew;
              } catch {
                // Leave the button where it is; trying again is free.
                return false;
              } finally {
                loadingBeforeRef.current = false;
                if (activeIdRef.current === targetSessionId) {
                  setLoadingBefore(false);
                }
              }
            }}
            onSend={async (msg, options) => {
              await api.prompt(active.id, msg, options);
              refreshSessions();
            }}
            onAbort={async () => {
              try {
                await api.abort(active.id);
                refreshSessions().catch(() => {});
              } catch (e) {
                setError(String(e));
              }
            }}
            onClientCommand={async (name, args) => {
              try {
                if (name === "settings") {
                  navigate(`/s/${active.id}/settings/general`);
                } else if (name === "new" || name === "clear") {
                  await startChat(active.workspace, active.agent_id ?? undefined);
                } else if (name === "name" && args.trim()) {
                  await api.renameSession(active.id, args.trim());
                  refreshSessions().catch(() => {});
                }
              } catch (e) {
                setError(String(e));
              }
            }}
          />
        ) : (
          <EmptyState hasSessions={sessions.length > 0} />
        )}
      </main>

      {active && uiQueue[0] && (
        <ExtensionDialog
          sessionId={active.id}
          request={uiQueue[0]}
          onDone={() => setUiQueue((q) => q.slice(1))}
        />
      )}

      {settings && (
        <ConfigModal
          initialTab={LEGACY_TABS[tab ?? ""] ?? (tab as Tab) ?? "general"}
          onClose={() => navigate(active ? `/s/${active.id}` : "/")}
        />
      )}

      <UpdateToast
        suppressAvailable={Boolean(settings && tab === "updates")}
        onOpenUpdates={() =>
          navigate(active ? `/s/${active.id}/settings/updates` : "/settings/updates")
        }
      />
    </div>
  );
}

function EmptyState({ hasSessions }: { hasSessions: boolean }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
      <div className="grid h-12 w-12 place-items-center rounded-2xl bg-surface text-xl text-fg-faint">
        π
      </div>
      <p className="text-sm text-fg-muted">
        {hasSessions ? "Pick a session on the left." : "Start a session to get going."}
      </p>
      <p className="max-w-xs text-xs text-fg-faint">
        Give it a task and close the tab — it keeps working, and picks up where it left off when you
        come back.
      </p>
    </div>
  );
}
