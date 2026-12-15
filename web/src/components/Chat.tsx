import { ActivityProgress } from './ActivityProgress';
import { useWorkPanels } from "../use-work-panels";
import { CanvasPanel } from "./CanvasPanel";
import { displaySpeechText } from "../voice";
import { latestBrowserActivity, latestTerminalActivity } from "../voice-browser";
import { VoiceControl } from "./VoiceControl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Streamdown, type DiagramPlugin } from "streamdown";
import {
  LuArrowLeft,
  LuArrowUp,
  LuAudioLines,
  LuFileText,
  LuFolderOpen,
  LuGitBranch,
  LuGitFork,
  LuGlobe,
  LuKanban,
  LuShieldAlert,
  LuShieldCheck,
  LuSquare,
  LuSquareTerminal,
} from "react-icons/lu";
import {
  api,
  type PiCommand,
  type PortalEvent,
  type Session,
  type SubagentItem,
  type SubagentPool,
  type UserQuestion,
} from "../api";
import type { PlaceAgent } from "../session-folders";
import { activity, buildTranscript, type Activity } from "../transcript";
import { HAS_MERMAID, loadMermaidPlugin } from "../mermaid";
import { useResolvedTheme } from "../theme";
import { ComposerBar } from "./ComposerBar";
import { FilesPanel } from "./FilesPanel";
import { GitPanel } from "./GitPanel";
import { KanbanPanel } from "./KanbanPanel";
import { QuestionCard } from "./QuestionCard";
import { SubagentsPanel } from "./SubagentsPanel";
import { TerminalPanel } from "./TerminalPanel";

/**
 * Context the portal attaches to a message, and what to call it.
 *
 * The agent needs to be told who is speaking and what it said while nobody was
 * talking to it. A person reading the transcript does not — they wrote the
 * message, so seeing their own words buried under three framing blocks is
 * noise. Folded away rather than dropped: it is still what the model saw, and
 * when a reply looks strange this is usually why.
 */
/** Keep in step with what the server attaches — see channels/supervisor.ts. */
const CONTEXT_BLOCKS: { tag: string; label: string }[] = [
  { tag: "speaker", label: "Speaker" },
  { tag: "sent-since-you-last-spoke", label: "Sent while idle" },
  { tag: "answer-from-primary", label: "Answer" },
  { tag: "channel-instructions", label: "Channel instructions" },
  { tag: "routine", label: "Routine" },
  { tag: "heartbeat", label: "Heartbeat" },
  { tag: "subagent-result", label: "Subagent result" },
];

function splitContext(raw: string): { text: string; blocks: { label: string; body: string }[] } {
  let text = raw;
  const blocks: { label: string; body: string }[] = [];
  for (const { tag, label } of CONTEXT_BLOCKS) {
    // The opening tag may carry attributes, as <routine name="..."> does.
    const re = new RegExp(`<${tag}(\\s[^>]*)?>[\\s\\S]*?</${tag}>`, "g");
    text = text.replace(re, (match) => {
      const body = match
        .replace(new RegExp(`^<${tag}(\\s[^>]*)?>`), "")
        .replace(new RegExp(`</${tag}>$`), "")
        .trim();
      if (body) blocks.push({ label, body });
      return "";
    });
  }
  return { text: text.trim(), blocks };
}

function ContextChip({ label, body }: { label: string; body: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        onClick={() => setOpen((v) => !v)}
        className={`rounded-full px-2 py-0.5 text-[11px] transition ${
          open
            ? "bg-accent/20 text-accent"
            : "bg-fg/5 text-fg-faint hover:bg-fg/10 hover:text-fg-muted"
        }`}
        title="Context the portal attached to this message"
      >
        {label}
      </button>
      {open && (
        <pre className="mt-1 w-full whitespace-pre-wrap rounded-lg bg-fg/5 p-2 text-left text-[11px] leading-relaxed text-fg-muted">
          {body}
        </pre>
      )}
    </>
  );
}

export function Chat({
  session,
  parentSession,
  agents = [],
  events,
  onSend,
  onAbort,
  onClientCommand,
  onOpenSession,
  onOpenBoard,
  hasEarlier,
  loadingEarlier,
  onLoadEarlier,
}: {
  session: Session;
  parentSession?: Session | null;
  agents?: readonly PlaceAgent[];
  events: PortalEvent[];
  hasEarlier?: boolean;
  loadingEarlier?: boolean;
  onLoadEarlier?: () => void;
  onSend: (
    message: string,
    options?: { voice?: boolean; deliver?: "steer" | "followUp" },
  ) => Promise<void>;
  onAbort: () => Promise<void>;
  /** Builtins the portal itself services — /settings, /new, /name. */
  onClientCommand: (name: string, args: string) => void | Promise<void>;
  onOpenSession?: (id: string) => void;
  onOpenBoard?: (boardId?: string) => void;
}) {
  const [input, setInput] = useState("");
  const [voiceMode, setVoiceMode] = useState(false);
  const [canvasOpen, setCanvasOpen] = useState(false);
  const [voiceHost, setVoiceHost] = useState<HTMLDivElement | null>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [panelRequest, setPanelRequest] = useState<"model" | "effort" | null>(null);
  // Whether there is a browser to watch, and whether you are watching it. Asked
  // once — the answer only changes when somebody installs or removes one.
  const [browserUp, setBrowserUp] = useState(false);
  const [watching, setWatching] = useState(false);
  const [terminal, setTerminal] = useState(false);
  const [subagentsOpen, setSubagentsOpen] = useState(false);
  const [kanbanOpen, setKanbanOpen] = useState(false);
  const [kanbanRequestedBoardId, setKanbanRequestedBoardId] = useState<string | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [gitOpen, setGitOpen] = useState(false);
  const [requestedFile, setRequestedFile] = useState<{ path: string; seq: number } | null>(null);
  const [subagentItems, setSubagentItems] = useState<SubagentItem[]>([]);
  const [subagentPool, setSubagentPool] = useState<SubagentPool>({
    running: 0,
    queued: 0,
    maxParallel: 3,
  });
  const [deliverMode, setDeliverMode] = useState<"steer" | "followUp">("steer");
  const [pendingQuestions, setPendingQuestions] = useState<UserQuestion[]>([]);
  const [guardTainted, setGuardTainted] = useState(false);
  const [trustedFlagIds, setTrustedFlagIds] = useState<Set<string>>(new Set());
  const [trustingId, setTrustingId] = useState<string | null>(null);

  const loadGuardState = useCallback(() => {
    api
      .sessionGuard(session.id)
      .then((g) => {
        setGuardTainted(g.tainted);
        setTrustedFlagIds(new Set(g.trustedIds));
      })
      .catch(() => {});
  }, [session.id]);

  useEffect(() => {
    setGuardTainted(false);
    setTrustedFlagIds(new Set());
    loadGuardState();
  }, [loadGuardState]);

  const trustFlaggedResult = async (resultId: string) => {
    setTrustingId(resultId);
    try {
      const res = await api.trustFlagged(session.id, resultId);
      setGuardTainted(res.tainted);
      setTrustedFlagIds(new Set(res.trustedIds));
    } catch {
      // ignore transient error
    } finally {
      setTrustingId(null);
    }
  };

  const loadQuestions = useCallback(() => {
    api
      .sessionUserQuestions(session.id)
      .then((r) => setPendingQuestions(r.questions))
      .catch(() => {});
  }, [session.id]);

  useEffect(() => {
    setPendingQuestions([]);
    loadQuestions();
  }, [loadQuestions]);

  // Keep pending QuestionCards synced in real time via SSE events.
  const questionEventSeq = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "user_question_request" || events[i].type === "user_question_cancel") {
        return events[i].seq;
      }
    }
    return 0;
  }, [events]);
  useEffect(() => {
    if (questionEventSeq) loadQuestions();
  }, [questionEventSeq, loadQuestions]);

  const isTopLevel = !session.parent_id && session.kind !== "heartbeat";
  const loadSubagents = useCallback(() => {
    if (!isTopLevel) {
      setSubagentItems([]);
      return;
    }
    api
      .sessionSubagents(session.id)
      .then((r) => {
        setSubagentItems(r.subagents);
        setSubagentPool(r.pool);
      })
      .catch(() => {});
  }, [session.id, isTopLevel]);

  useEffect(() => {
    setSubagentItems([]);
    if (!isTopLevel) {
      setSubagentsOpen(false);
      return;
    }
    loadSubagents();
    const t = setInterval(loadSubagents, 5000);
    return () => clearInterval(t);
  }, [loadSubagents, isTopLevel]);

  // Refresh immediately whenever a subagent_update SSE event lands on this chat.
  const subagentEventSeq = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "subagent_update") return events[i].seq;
    }
    return 0;
  }, [events]);
  useEffect(() => {
    if (subagentEventSeq) loadSubagents();
  }, [subagentEventSeq, loadSubagents]);

  // Trigger Kanban side panel refresh immediately on any kanban_update SSE event.
  const kanbanEventSeq = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "kanban_update") return events[i].seq;
    }
    return 0;
  }, [events]);

  const activeSubagents = useMemo(
    () => subagentItems.filter((s) => s.status === "running" || s.status === "queued"),
    [subagentItems],
  );
  useWorkPanels(!voiceMode && watching, !voiceMode && terminal, canvasOpen, panel => { if(panel === "browser") setWatching(false); else if(panel === "terminal") setTerminal(false); else setCanvasOpen(false); });
  const browserPane = useRef<HTMLDivElement>(null);

  // Kept across reloads: a width you dragged is a preference, and losing it on
  // every refresh makes the handle feel decorative.
  const [asideWidth, setAsideWidth] = useState(() =>
    Number(localStorage.getItem("panelWidth")) || 560
  );
  const [split, setSplit] = useState(() => Number(localStorage.getItem("panelSplit")) || 0.55);
  useEffect(() => localStorage.setItem("panelWidth", String(asideWidth)), [asideWidth]);
  useEffect(() => localStorage.setItem("panelSplit", String(split)), [split]);

  /**
   * Dragging, on pointer events rather than mouse ones.
   *
   * Capture keeps the drag alive when the pointer crosses the iframe — without
   * it the frame swallows the move events and the panel stops following
   * halfway across.
   */
  const dragWidth = (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startWidth = asideWidth;
    const move = (ev: PointerEvent) => {
      const next = startWidth - (ev.clientX - startX);
      setAsideWidth(Math.min(Math.max(next, 320), window.innerWidth * 0.75));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const dragSplit = (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const box = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
    const move = (ev: PointerEvent) => {
      const ratio = (ev.clientY - box.top) / box.height;
      setSplit(Math.min(Math.max(ratio, 0.15), 0.85));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const bottomRef = useRef<HTMLDivElement>(null);
  const settled = useRef(false);
  const items = useMemo(() => buildTranscript(events), [events]);

  // Refresh guard state whenever a new flagged tool result lands in this chat.
  const latestFlagId = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (it.kind === "tool" && it.flagged) return it.flagged.id;
    }
    return "";
  }, [items]);
  useEffect(() => {
    if (latestFlagId) loadGuardState();
  }, [latestFlagId, loadGuardState]);


  // Diagrams: the plugin is only fetched once a reply actually contains a
  // mermaid fence, and mermaid bakes its palette into the SVG, so it is handed
  // the theme rather than left to guess at dark text on a dark background.
  const wantsMermaid = useMemo(
    () => items.some((item) => item.kind === "assistant" && HAS_MERMAID.test(item.text ?? "")),
    [items],
  );
  const [mermaid, setMermaid] = useState<DiagramPlugin | null>(null);
  const theme = useResolvedTheme();
  const mermaidOptions = useMemo(
    () => ({ config: { theme: theme === "light" ? ("default" as const) : ("dark" as const) } }),
    [theme],
  );

  useEffect(() => {
    if (!wantsMermaid || mermaid) return;
    let live = true;
    loadMermaidPlugin().then(
      (plugin) => live && setMermaid(plugin),
      // A failed chunk fetch leaves the fence as a code block, which is still
      // readable — better than an error where the answer should be.
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [wantsMermaid, mermaid]);
  const running = session.status === "running";

  // What it is doing, and for how long. The clock ticks only while something is
  // running, so an idle session re-renders no more than it used to.
  const phase = useMemo(() => (running ? activity(events) : null), [running, events]);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);

  // Commands come from pi at runtime, so anything a newly installed package
  // registers shows up here without the portal knowing about it in advance.
  const [commands, setCommands] = useState<PiCommand[]>([]);
  useEffect(() => {
    api
      .commands(session.id)
      .then((r) => setCommands(r.commands))
      .catch(() => setCommands([]));
    // Refetch when a run ends: installing an extension mid-session should make
    // its commands show up without a reload.
  }, [session.id, running]);

  // Show the palette while the composer holds a bare "/name" prefix.
  const slashQuery = /^\/([\w:-]*)$/.exec(input.trimStart());
  const matches = slashQuery
    ? commands.filter((c) => c.name.toLowerCase().startsWith(slashQuery[1].toLowerCase())).slice(0, 8)
    : [];

  useEffect(() => {
    // Only offered where it would work: an iframe needs a secure context, and
    // over plain HTTP the client inside it refuses to start.
    settled.current = false;
    if (!window.isSecureContext) return;
    api
      .browser()
      .then((b) => setBrowserUp(b.install.container === "running"))
      .catch(() => setBrowserUp(false));
  }, []);

  useEffect(() => {
    // Jump on the first paint, glide afterwards. Smooth-scrolling through a
    // whole replayed conversation is the thing that looked broken on refresh.
    bottomRef.current?.scrollIntoView({ behavior: settled.current ? "smooth" : "auto" });
    settled.current = true;
  }, [items.length, events.length]);

  const send = async () => {
    const msg = input.trim();
    if (!msg || sending) return;

    // Some builtins are UI, not prompts: /model opens the picker the pill uses,
    // /settings opens the modal. Sending them to pi would just be a chat line.
    const parsed = /^\/([\w-]+)\s*(.*)$/.exec(msg);
    const client = parsed
      ? commands.find((c) => c.name === parsed[1] && c.where === "client")
      : undefined;
    if (client && parsed) {
      setInput("");
      if (client.name === "model") setPanelRequest("model");
      else await onClientCommand(client.name, parsed[2]);
      return;
    }

    setSending(true);
    setSendError(null);
    setInput("");
    try {
      const opts: { voice?: boolean; deliver?: "steer" | "followUp" } = {};
      if (voiceMode) opts.voice = true;
      if (running) opts.deliver = deliverMode;
      await onSend(msg, Object.keys(opts).length ? opts : undefined);
    } catch (e) {
      setInput(msg);
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="session-workspace relative flex h-full min-h-0 flex-col">
      <CanvasPanel showToggle={false} key={session.id} sessionId={session.id} open={canvasOpen} setOpen={setCanvasOpen}/>
      <div ref={setVoiceHost} className={voiceMode ? "flex min-h-0 flex-1 flex-col" : "hidden"} />
      <header className={voiceMode ? "hidden" : "border-b border-line px-4 py-3"}>
        <div className="mx-auto flex w-full max-w-3xl items-center gap-3">
        <div className="min-w-0">
          {session.parent_id && onOpenSession && (
            <button
              type="button"
              onClick={() => onOpenSession(session.parent_id!)}
              className="mb-0.5 inline-flex items-center gap-1 text-[11px] text-accent hover:underline"
            >
              <LuArrowLeft className="h-3 w-3" />
              Back to {parentSession?.title || "parent chat"}
            </button>
          )}
          <h2 className="truncate text-sm font-medium text-fg">{session.title}</h2>
          <p className="truncate font-mono text-[11px] text-fg-faint">{session.workspace}</p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {guardTainted && (
            <span
              title="Flagged untrusted content was read in this chat — sensitive actions require confirmation until trusted"
              className="inline-flex items-center gap-1 rounded-md border border-warn/30 bg-warn/10 px-2 py-0.5 text-[11px] text-warn"
            >
              <LuShieldAlert className="h-3 w-3 shrink-0" />
              Guard active
            </span>
          )}
          {session.status === "interrupted" && (
            <span className="rounded-md bg-warn/10 px-2 py-0.5 text-[11px] text-warn">
              interrupted — send a message to resume
            </span>
          )}
          {isTopLevel && (
            <button
              type="button"
              onClick={() => setSubagentsOpen((v) => !v)}
              title={subagentsOpen ? "Hide subagents panel" : "Show subagents & swarm workers"}
              aria-expanded={subagentsOpen}
              className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition ${
                subagentsOpen
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
              }`}
            >
              <LuGitFork className="h-3.5 w-3.5" />
              {activeSubagents.length > 0 ? (
                <span className="rounded-full bg-accent px-1.5 text-[10px] font-semibold text-canvas">
                  {activeSubagents.length}
                </span>
              ) : subagentItems.length > 0 ? (
                <span className="text-[10px] tabular-nums text-fg-faint">
                  {subagentItems.length}
                </span>
              ) : null}
            </button>
          )}
          {browserUp && (
            <button
              onClick={() => setWatching((v) => !v)}
              title={
                watching ? "Hide the browser" : "Watch the browser the agent is driving"
              }
              className={`rounded-lg border px-2 py-1 text-xs transition ${
                watching
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
              }`}
            >
              <LuGlobe className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={() => setFilesOpen((v) => !v)}
            title={filesOpen ? "Hide Files panel" : "Browse & edit workspace files"}
            aria-expanded={filesOpen}
            className={`rounded-lg border px-2 py-1 text-xs transition ${
              filesOpen
                ? "border-accent/40 bg-accent/10 text-accent"
                : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
            }`}
          >
            <LuFolderOpen className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setGitOpen((v) => !v)}
            title={gitOpen ? "Hide Git panel" : "Inspect diffs, commits, branches & PRs"}
            aria-expanded={gitOpen}
            className={`rounded-lg border px-2 py-1 text-xs transition ${
              gitOpen
                ? "border-accent/40 bg-accent/10 text-accent"
                : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
            }`}
          >
            <LuGitBranch className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setKanbanOpen((v) => !v)}
            title={kanbanOpen ? "Hide Kanban board panel" : "Show Kanban board panel"}
            aria-expanded={kanbanOpen}
            className={`rounded-lg border px-2 py-1 text-xs transition ${
              kanbanOpen
                ? "border-accent/40 bg-accent/10 text-accent"
                : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
            }`}
          >
            <LuKanban className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => setTerminal((v) => !v)}
            title={terminal ? "Hide the terminal" : "Open a shell in this workspace"}
            className={`rounded-lg border px-2 py-1 text-xs transition ${
              terminal
                ? "border-accent/40 bg-accent/10 text-accent"
                : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
            }`}
          >
            <LuSquareTerminal className="h-3.5 w-3.5" />
          </button>
          <button onClick={() => setCanvasOpen(v => !v)} aria-label="Session canvases" title="Session canvases" aria-expanded={canvasOpen}
            className={`rounded-lg border px-2 py-1 text-xs transition ${canvasOpen ? 'border-accent/40 bg-accent/10 text-accent' : 'border-line text-fg-muted hover:bg-fg/5 hover:text-fg'}`}>
            <LuFileText className="h-3.5 w-3.5" />
          </button>
        </div>
        </div>
        {isTopLevel && activeSubagents.length > 0 && (
          <div className="mx-auto mt-2 flex w-full max-w-3xl flex-wrap items-center gap-1.5">
            {activeSubagents.map((sub) => (
              <button
                key={sub.id}
                type="button"
                onClick={() => (onOpenSession ? onOpenSession(sub.id) : setSubagentsOpen(true))}
                title={`${sub.title} (${sub.status}) — click to open child chat`}
                className="inline-flex max-w-[14rem] items-center gap-1.5 rounded-full border border-accent/30 bg-accent/10 px-2.5 py-0.5 text-[11px] text-accent transition hover:bg-accent/20"
              >
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                    sub.status === "queued" ? "bg-warn animate-pulse" : "bg-accent animate-pulse"
                  }`}
                />
                <span className="truncate">{sub.title}</span>
              </button>
            ))}
          </div>
        )}
      </header>

      <div className={voiceMode ? "hidden" : "flex min-h-0 flex-1"}>
      <div className="flex min-w-0 flex-1 flex-col">
      <div className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto w-full max-w-3xl space-y-3">
        {hasEarlier && (
          <div className="flex justify-center pb-2">
            <button
              onClick={onLoadEarlier}
              disabled={loadingEarlier}
              className="rounded-lg border border-line px-3 py-1 text-xs text-fg-muted transition hover:bg-fg/5 hover:text-fg disabled:opacity-50"
            >
              {loadingEarlier ? "Loading…" : "Load earlier messages"}
            </button>
          </div>
        )}

        {items.length === 0 && (
          <div className="pt-16 text-center">
            <p className="text-sm text-fg-muted">Give pi a task.</p>
            <p className="mt-1 text-xs text-fg-faint">You can close this tab — it keeps working.</p>
          </div>
        )}

        {items.map((item) => {
          if (item.kind === "user") {
            const { text, blocks } = splitContext(item.text);
            // Nothing but framing: the portal spoke, not a person. Drawing it as
            // a message bubble with no message in it reads as something broken.
            if (!text) {
              return (
                <div key={item.id} className="flex flex-wrap justify-end gap-1">
                  {blocks.map((b, i) => (
                    <ContextChip key={i} label={b.label} body={b.body} />
                  ))}
                </div>
              );
            }
            return (
              <div key={item.id} className="flex justify-end">
                <div className="max-w-[80%] rounded-2xl rounded-br-md bg-accent/10 px-3.5 py-2 text-sm text-fg ring-1 ring-inset ring-accent/15">
                  {item.audio && <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-medium tracking-wide text-accent" title="Sent in voice mode"><LuAudioLines size={13} aria-hidden="true" /><span>Audio</span></div>}
                  <div className="whitespace-pre-wrap">{text}</div>
                  {blocks.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap justify-end gap-1">
                      {blocks.map((b, i) => (
                        <ContextChip key={i} label={b.label} body={b.body} />
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          }
          if (item.kind === "assistant") {
            return (
              <div key={item.id} className="max-w-[90%]">
                {item.thinking && (
                  <details className="mb-1 text-xs text-fg-subtle">
                    <summary className="cursor-pointer hover:text-fg-muted">thinking</summary>
                    <div className="mt-1 whitespace-pre-wrap border-l border-line pl-2">
                      {item.thinking}
                    </div>
                  </details>
                )}
                {item.text && (
                  <div className="md text-sm leading-relaxed text-fg">
                    {/* Streamdown rather than plain markdown: a reply arrives a
                        token at a time, so half of it is briefly malformed —
                        an unclosed fence, a half-written link — and a strict
                        renderer flickers between interpretations as it lands.
                        A reasoning model also sometimes closes a thought inside
                        the answer; that stray tag is noise to whoever reads it. */}
                    <Streamdown
                      parseIncompleteMarkdown
                      shikiTheme={["github-light", "github-dark"]}
                      plugins={mermaid ? { mermaid } : undefined}
                      mermaid={mermaidOptions}
                    >
                      {(item.audio ? displaySpeechText(item.text, item.done) : item.text).replace(/<\/?think(ing)?>/gi, "")}
                    </Streamdown>
                  </div>
                )}
              </div>
            );
          }
          if (item.kind === "tool") {
            const tone =
              item.status === "error"
                ? "text-danger"
                : item.status === "running"
                  ? "text-accent"
                  : "text-fg-faint";
            if (item.status === "done" && item.name.startsWith("kanban_") && item.details?.did) {
              const summary = formatKanbanCallSummary(item.details);
              const boardId = item.details.board?.id as string | undefined;
              const boardName = item.details.board?.name as string | undefined;
              const cardId = item.details.card?.id as string | undefined;
              return (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-surface/70 px-3 py-1.5 text-xs text-fg-muted"
                >
                  <LuKanban className="h-3.5 w-3.5 shrink-0 text-accent" />
                  <span className="font-medium text-fg">{summary}</span>
                  {boardName && (
                    <span className="rounded bg-fg/8 px-1.5 py-0.5 text-[10px] text-fg-subtle">
                      {boardName}
                    </span>
                  )}
                  {cardId && (
                    <span className="font-mono text-[10px] text-fg-faint">{cardId}</span>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      if (boardId) setKanbanRequestedBoardId(boardId);
                      setKanbanOpen(true);
                    }}
                    className="ml-auto rounded-md border border-line px-2 py-0.5 text-[11px] text-accent transition hover:border-accent/40 hover:bg-accent/10"
                  >
                    Open board
                  </button>
                </div>
              );
            }
            const flag = item.flagged;
            const flagTrusted = flag ? trustedFlagIds.has(flag.id) : false;
            return (
              <div key={item.id}>
                <div className="flex items-center gap-2 py-0.5 font-mono text-[11px] text-fg-faint">
                  <span className={`shrink-0 ${tone}`}>
                    {item.status === "running" ? "◇" : item.status === "error" ? "✕" : "◆"}
                  </span>
                  <span className="shrink-0 text-fg-subtle">{item.name}</span>
                  {item.detail && <span className="truncate opacity-60">{item.detail}</span>}
                </div>
                {flag && (
                  <div
                    className={`mt-1 flex flex-wrap items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs ${
                      flagTrusted
                        ? "border-ok/25 bg-ok/5 text-fg-muted"
                        : "border-warn/35 bg-warn/10 text-warn"
                    }`}
                  >
                    {flagTrusted ? (
                      <LuShieldCheck className="h-3.5 w-3.5 shrink-0 text-ok" />
                    ) : (
                      <LuShieldAlert className="h-3.5 w-3.5 shrink-0" />
                    )}
                    <span className="min-w-0 flex-1">
                      {flagTrusted
                        ? `Trusted flagged result (${flag.signals.join(", ")})`
                        : `Suspected prompt injection (${flag.signals.join(", ")}) — risky actions require confirmation`}
                    </span>
                    {!flagTrusted && (
                      <button
                        type="button"
                        disabled={trustingId === flag.id}
                        onClick={() => void trustFlaggedResult(flag.id)}
                        className="rounded-md border border-warn/40 bg-surface/80 px-2 py-0.5 text-[11px] text-fg transition hover:bg-surface disabled:opacity-40"
                      >
                        {trustingId === flag.id ? "Trusting…" : "Trust this result"}
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          }
          return (
            <div
              key={item.id}
              className={`whitespace-pre-wrap rounded-lg px-3 py-2 text-xs ${
                item.tone === "error"
                  ? "bg-danger/10 text-danger"
                  : "bg-raised/60 text-fg-muted"
              }`}
            >
              {item.text}
            </div>
          );
        })}

          {running && phase && <ActivityLine phase={phase} now={now} />}
          <div ref={bottomRef} />
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        className="px-4 pb-4 pt-2 sm:px-6 sm:pb-5"
      >
        <div className="prompt-shell relative mx-auto w-full max-w-3xl">
        {pendingQuestions.map((q) => (
          <QuestionCard
            key={q.id}
            sessionId={session.id}
            question={q}
            onDone={() =>
              setPendingQuestions((prev) => prev.filter((item) => item.id !== q.id))
            }
          />
        ))}
        {matches.length > 0 && (
          <div className="absolute bottom-full left-0 right-0 mb-2 overflow-hidden rounded-xl border border-line bg-surface shadow-pop">
            {matches.map((c) => (
              <button
                key={c.name}
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  setInput(`/${c.name} `);
                }}
                className="flex w-full items-baseline gap-2 px-3 py-2 text-left transition hover:bg-fg/5"
              >
                <span className="font-mono text-xs text-accent">/{c.name}</span>
                <span className="truncate text-xs text-fg-subtle">{c.description}</span>
                <span className="ml-auto shrink-0 text-[10px] text-fg-faint">{c.source}</span>
              </button>
            ))}
          </div>
        )}
        {sendError && (
          <div className="mb-2 flex items-center justify-between gap-2 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">
            <span className="min-w-0 break-words">{sendError}</span>
            <button type="button" onClick={() => setSendError(null)} className="shrink-0 opacity-70 hover:opacity-100">
              Dismiss
            </button>
          </div>
        )}
        <textarea
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            if (sendError) setSendError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
          rows={2}
          placeholder={
            running
              ? deliverMode === "steer"
                ? "pi is working — send to steer mid-run…"
                : "pi is working — send to queue after this turn…"
              : "Describe the task…"
          }
          aria-label="Message"
          className="prompt-input"
        />
          <ComposerBar
            sessionId={session.id}
            session={session}
            running={running}
            panelRequest={panelRequest}
            onPanelConsumed={() => setPanelRequest(null)}
            actions={<>
              {running && (
                <button
                  type="button"
                  onClick={() =>
                    setDeliverMode((m) => (m === "steer" ? "followUp" : "steer"))
                  }
                  title={
                    deliverMode === "steer"
                      ? "Sending interrupts at the next step (click to switch to Queue)"
                      : "Sending queues for after the current turn (click to switch to Steer)"
                  }
                  className="rounded-lg border border-line px-2 py-1 text-[11px] text-fg-muted transition hover:border-accent/40 hover:text-fg"
                >
                  {deliverMode === "steer" ? "Steer" : "Queue"}
                </button>
              )}
              <VoiceControl canvasOpen={canvasOpen} onCanvasMinimize={()=>setCanvasOpen(false)} onCanvasToggle={()=>setCanvasOpen(value=>!value)} key={session.id} sessionId={session.id} items={items} running={running} onSend={onSend} onAbort={onAbort} stageTarget={voiceHost} onModeChange={setVoiceMode} title={session.title} browserAvailable={browserUp} browserActivity={latestBrowserActivity(events)} terminalActivity={latestTerminalActivity(events)} toolEvents={events} />
              {running && !input.trim() ? <button type="button" aria-label="Stop generation" title="Stop generation" onClick={onAbort} className="prompt-action prompt-stop">
                <LuSquare aria-hidden className="h-4 w-4" fill="currentColor" />
              </button> : <button type="submit" aria-label="Send message" title={running ? 'Send follow-up' : 'Send message'} disabled={sending || !input.trim()}
                className="prompt-action prompt-send">
                <LuArrowUp aria-hidden className="h-5 w-5" />
              </button>}
            </>}
          />
        </div>
      </form>
      </div>

      {/* Beside the conversation rather than above it: the page changing while
          the agent explains what it is doing is the thing worth seeing, and a
          strip across the top pushed the transcript out of view to show it. */}
      {(watching || terminal || subagentsOpen || kanbanOpen || filesOpen || gitOpen) && (
        <>
          <div
            onPointerDown={dragWidth}
            title="Drag to resize"
            className="w-1 shrink-0 cursor-col-resize bg-line transition hover:bg-accent/40"
          />
          <aside
            ref={browserPane}
            style={{ width: asideWidth }}
            className="flex shrink-0 flex-col overflow-hidden border-l border-line [&:fullscreen]:w-screen"
          >
            {watching && (
              <div
                className="flex min-h-0 flex-col bg-black"
                style={{
                  flex:
                    terminal || subagentsOpen || kanbanOpen || filesOpen || gitOpen
                      ? `${split} 1 0%`
                      : "1 1 0%",
                }}
              >
                <div className="flex items-center gap-2 border-b border-line bg-surface px-3 py-1.5">
                  <span className="text-[11px] text-fg-subtle">Browser</span>
                  <button
                    onClick={() => browserPane.current?.requestFullscreen?.()}
                    className="ml-auto rounded px-1.5 py-0.5 text-[11px] text-fg-faint transition hover:text-fg"
                  >
                    Fullscreen
                  </button>
                  <button
                    onClick={() => setWatching(false)}
                    title="Collapse"
                    className="rounded px-1.5 py-0.5 text-[11px] text-fg-faint transition hover:text-fg"
                  >
                    ✕
                  </button>
                </div>
                <iframe
                  src="/browser-ui/"
                  title="The agent's browser"
                  className="min-h-0 flex-1 border-0"
                  allow="clipboard-read; clipboard-write; fullscreen"
                />
              </div>
            )}

            {watching && (terminal || subagentsOpen || kanbanOpen || filesOpen || gitOpen) && (
              <div
                onPointerDown={dragSplit}
                title="Drag to resize"
                className="h-1 shrink-0 cursor-row-resize bg-line transition hover:bg-accent/40"
              />
            )}

            {terminal && (
              <div
                className="flex min-h-0 flex-col"
                style={{
                  flex:
                    watching || subagentsOpen || kanbanOpen || filesOpen || gitOpen
                      ? `${1 - split} 1 0%`
                      : "1 1 0%",
                }}
              >
                <div className="flex items-center gap-2 border-b border-line bg-surface px-3 py-1.5">
                  <span className="text-[11px] text-fg-subtle">Terminal</span>
                  <span className="truncate font-mono text-[10px] text-fg-faint">
                    {session.workspace}
                  </span>
                  <button
                    onClick={() => setTerminal(false)}
                    title="Collapse"
                    className="ml-auto rounded px-1.5 py-0.5 text-[11px] text-fg-faint transition hover:text-fg"
                  >
                    ✕
                  </button>
                </div>
                <div className="min-h-0 flex-1">
                  <TerminalPanel sessionId={session.id} />
                </div>
              </div>
            )}

            {terminal && (subagentsOpen || kanbanOpen || filesOpen || gitOpen) && (
              <div className="h-px shrink-0 bg-line" />
            )}

            {filesOpen && (
              <div className="flex min-h-0 flex-1 flex-col">
                <FilesPanel
                  sessionId={session.id}
                  workspace={session.workspace}
                  events={events}
                  requestedFile={requestedFile}
                  onClose={() => setFilesOpen(false)}
                />
              </div>
            )}

            {filesOpen && (gitOpen || (subagentsOpen && isTopLevel) || kanbanOpen) && (
              <div className="h-px shrink-0 bg-line" />
            )}

            {gitOpen && (
              <div className="flex min-h-0 flex-1 flex-col">
                <GitPanel
                  sessionId={session.id}
                  events={events}
                  running={running}
                  onOpenFile={(relPath) => {
                    setRequestedFile((prev) => ({ path: relPath, seq: (prev?.seq ?? 0) + 1 }));
                    setFilesOpen(true);
                  }}
                  onClose={() => setGitOpen(false)}
                />
              </div>
            )}

            {gitOpen && ((subagentsOpen && isTopLevel) || kanbanOpen) && (
              <div className="h-px shrink-0 bg-line" />
            )}

            {subagentsOpen && isTopLevel && (
              <div className="flex min-h-0 flex-1 flex-col">
                <SubagentsPanel
                  sessionId={session.id}
                  items={subagentItems}
                  pool={subagentPool}
                  agents={agents}
                  onOpenChat={(id) => onOpenSession?.(id)}
                  onRefresh={loadSubagents}
                  onClose={() => setSubagentsOpen(false)}
                />
              </div>
            )}

            {subagentsOpen && isTopLevel && kanbanOpen && <div className="h-px shrink-0 bg-line" />}

            {kanbanOpen && (
              <div className="flex min-h-0 flex-1 flex-col">
                <KanbanPanel
                  sessionId={session.id}
                  workspace={session.workspace}
                  agents={agents}
                  requestedBoardId={kanbanRequestedBoardId}
                  refreshSignal={kanbanEventSeq}
                  onOpenSession={(id) => onOpenSession?.(id)}
                  onOpenFullBoard={onOpenBoard}
                  onClose={() => setKanbanOpen(false)}
                />
              </div>
            )}
          </aside>
        </>
      )}
      </div>
    </div>
  );
}

/**
 * The line that says what the agent is doing.
 *
 * The elapsed count is the point of it: "processing the prompt" for four
 * seconds is normal and "processing the prompt" for four minutes is a question,
 * and only one of those is worth interrupting. Where llama.cpp reports its own
 * prefill, the bar is its numbers rather than an animation standing in for
 * progress — a cached prefix shows as already done, because it is.
 */
function ActivityLine({ phase, now }: { phase: Activity; now: number }) {
  if (phase.label === 'processing the prompt' || phase.label === 'compacting the conversation') return <ActivityProgress phase={phase} />;
  const seconds = phase.since ? Math.floor((now - phase.since) / 1000) : 0;
  const p = phase.prefill;
  // `processed` already counts the cached prefix — llama.cpp reports the first
  // batch as processed == cache, so adding them overshoots the total.
  const done = p ? Math.min(p.total, p.processed) : 0;
  const percent = p && p.total > 0 ? Math.round((done / p.total) * 100) : null;

  return (
    <div className="py-1 text-xs text-fg-subtle">
      <div className="flex items-center gap-1.5">
        <span className="h-1 w-1 animate-pulse rounded-full bg-accent" />
        <span>{phase.label}</span>
        {percent !== null && <span className="text-fg-muted">{percent}%</span>}
        {seconds >= 2 && <span className="text-fg-faint">· {formatElapsed(seconds)}</span>}
      </div>
      {p && p.total > 0 && (
        <div className="mt-1 flex items-center gap-2">
          <div className="h-1 w-40 overflow-hidden rounded-full bg-fg/10">
            <div
              className="h-full rounded-full bg-accent transition-[width] duration-500"
              style={{ width: `${Math.min(100, (done / p.total) * 100)}%` }}
            />
          </div>
          <span className="font-mono text-[10px] text-fg-faint">
            {tokens(done)}/{tokens(p.total)} tokens
            {p.cache > 0 && ` · ${tokens(p.cache)} from cache`}
          </span>
        </div>
      )}
    </div>
  );
}

const formatElapsed = (s: number) =>
  s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;

const tokens = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

function formatKanbanCallSummary(details: Record<string, any>): string {
  const did = details.did as string | undefined;
  const title = details.card?.title ? `"${details.card.title}"` : "card";
  switch (did) {
    case "listed": {
      const n = Number(details.boards ?? 0);
      return `Listed ${n} kanban board${n === 1 ? "" : "s"}`;
    }
    case "read":
      return "Read kanban board";
    case "created-board":
      return `Created board "${details.board?.name ?? ""}"`;
    case "added-column":
      return `Added column "${details.column ?? ""}"`;
    case "added-card":
      return `Added ${title}${details.card?.column ? ` to ${details.card.column}` : ""}`;
    case "updated-card":
      return `Updated ${title}${Array.isArray(details.fields) && details.fields.length ? ` (${details.fields.join(", ")})` : ""}`;
    case "moved-card":
      return details.from && details.column && details.from !== details.column
        ? `Moved ${title} from ${details.from} to ${details.column}`
        : `Reordered ${title}${details.column ? ` in ${details.column}` : ""}`;
    case "archived-card":
      return `Archived ${title}`;
    default:
      return "Updated kanban board";
  }
}
