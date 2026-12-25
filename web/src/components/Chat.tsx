import { ActivityProgress } from './ActivityProgress';
import { useWorkPanels } from "../use-work-panels";
import { CanvasPanel } from "./CanvasPanel";
import { displaySpeechText } from "../voice";
import { latestBrowserActivity, latestTerminalActivity } from "../voice-browser";
import { VoiceControl } from "./VoiceControl";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Streamdown, type DiagramPlugin } from "streamdown";
import {
  LuArrowDown,
  LuArrowLeft,
  LuArrowUp,
  LuAudioLines,
  LuCheck,
  LuCompass,
  LuCopy,
  LuFileText,
  LuFilm,
  LuFolderOpen,
  LuGitBranch,
  LuGitFork,
  LuGlobe,
  LuImagePlus,
  LuKanban,
  LuLoader,
  LuPencil,
  LuPlay,
  LuRotateCw,
  LuShieldAlert,
  LuShieldCheck,
  LuSquare,
  LuSquareTerminal,
  LuTrash2,
  LuX,
} from "react-icons/lu";
import {
  api,
  type MediaItem,
  type PiCommand,
  type PortalEvent,
  type QueuedPrompt,
  type Session,
  type SubagentItem,
  type SubagentPool,
  type UserQuestion,
} from "../api";
import type { PlaceAgent } from "../session-folders";
import { activity, buildTranscript, type Activity } from "../transcript";
import { HAS_MERMAID, loadMermaidPlugin } from "../mermaid";
import { useResolvedTheme } from "../theme";
import { CodeBlock } from "./CodeBlock";
import { ComposerBar } from "./ComposerBar";
import { FilesPanel } from "./FilesPanel";
import { GitPanel } from "./GitPanel";
import { KanbanPanel } from "./KanbanPanel";
import { ConfirmDialog } from "./Modal";
import { PanelDockShell, type DockablePanel } from "./PanelDockShell";
import { QuestionCard } from "./QuestionCard";
import { ReplyStatsLine } from "./ReplyStats";
import { SubagentsPanel } from "./SubagentsPanel";
import { TerminalPanel } from "./TerminalPanel";
import { VectorSpaceExplorer } from "./VectorSpaceExplorer";

const STREAMDOWN_COMPONENTS = { pre: CodeBlock };
const COMPOSER_HEIGHT_KEY = "pythagoras.composerHeight";
const MAX_ATTACHMENTS = 8;
const MAX_MEDIA_BYTES = 25 * 1024 * 1024;
const MEDIA_ACCEPT = "image/png,image/jpeg,image/webp,image/gif,video/mp4,video/webm";
const SUPPORTED_MEDIA_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
  "video/mp4",
  "video/webm",
]);
const SUPPORTED_MEDIA_EXT_RE = /\.(png|jpe?g|webp|gif|mp4|webm)$/i;

type PendingMedia =
  | {
      localId: string;
      status: "uploading";
      name: string;
      kind: "image" | "video";
      previewUrl: string;
    }
  | {
      localId: string;
      status: "ready";
      item: MediaItem;
      previewUrl: string;
    };

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error(`Failed to read ${file.name || "file"}`));
    reader.readAsDataURL(file);
  });
}

function isSupportedMediaFile(file: File): boolean {
  if (file.type && SUPPORTED_MEDIA_MIMES.has(file.type.toLowerCase())) return true;
  if (file.name && SUPPORTED_MEDIA_EXT_RE.test(file.name)) return true;
  return false;
}

function mediaKindForFile(file: File): "image" | "video" {
  if (file.type.toLowerCase().startsWith("video/") || /\.(mp4|webm)$/i.test(file.name)) {
    return "video";
  }
  return "image";
}

function defaultMediaFilename(file: File): string {
  const raw = (file.name || "").trim();
  if (raw && raw.toLowerCase() !== "image.png") return raw;
  const ext =
    file.type === "image/jpeg"
      ? "jpg"
      : file.type === "image/webp"
        ? "webp"
        : file.type === "image/gif"
          ? "gif"
          : file.type === "video/mp4"
            ? "mp4"
            : file.type === "video/webm"
              ? "webm"
              : "png";
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  return `pasted-${stamp}.${ext}`;
}

function readComposerHeight(): number | null {
  try {
    const raw = Number(localStorage.getItem(COMPOSER_HEIGHT_KEY));
    return Number.isFinite(raw) && raw >= 56 && raw <= 480 ? raw : null;
  } catch {
    return null;
  }
}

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
  onLoadEarlier?: () => Promise<boolean> | boolean | void;
  onSend: (
    message: string,
    options?: { voice?: boolean; deliver?: "steer" | "followUp"; mediaIds?: string[] },
  ) => Promise<void>;
  onAbort: () => Promise<void>;
  /** Builtins the portal itself services — /settings, /new, /name. */
  onClientCommand: (name: string, args: string) => void | Promise<void>;
  onOpenSession?: (id: string) => void;
  onOpenBoard?: (boardId?: string) => void;
}) {
  const [input, setInput] = useState("");
  const [pendingMedia, setPendingMedia] = useState<PendingMedia[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const pendingMediaRef = useRef<PendingMedia[]>([]);
  pendingMediaRef.current = pendingMedia;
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
  const [semanticOpen, setSemanticOpen] = useState(false);
  const [requestedSemanticNode, setRequestedSemanticNode] = useState<{ id: string; seq: number } | null>(null);
  const [semanticError, setSemanticError] = useState<string | null>(null);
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
  const [queued, setQueued] = useState<QueuedPrompt[]>([]);
  const [editingQueueSeq, setEditingQueueSeq] = useState<number | null>(null);
  const [editingQueueText, setEditingQueueText] = useState("");
  const [editingQueueDeliver, setEditingQueueDeliver] = useState<"steer" | "followUp">("followUp");
  const [queueBusy, setQueueBusy] = useState(false);
  const [editingMsgSeq, setEditingMsgSeq] = useState<number | null>(null);
  const [editingMsgText, setEditingMsgText] = useState("");
  const [msgBusy, setMsgBusy] = useState(false);
  const [pendingDeleteSeq, setPendingDeleteSeq] = useState<number | null>(null);
  const [copiedReplyId, setCopiedReplyId] = useState<string | null>(null);
  const [following, setFollowing] = useState(true);
  const [composerHeight, setComposerHeight] = useState<number | null>(() => readComposerHeight());
  const scrollRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const prevScrollAnchorRef = useRef<{ height: number; top: number } | null>(null);
  const activeSessionIdRef = useRef(session.id);
  activeSessionIdRef.current = session.id;
  const uploadAbortRef = useRef<AbortController | null>(null);

  const loadQueue = useCallback(() => {
    api
      .sessionQueue(session.id)
      .then((r) => setQueued(r.queued))
      .catch(() => {});
  }, [session.id]);

  useEffect(() => {
    setQueued([]);
    setEditingQueueSeq(null);
    setEditingMsgSeq(null);
    setPendingDeleteSeq(null);
    setFollowing(true);
    loadQueue();
  }, [loadQueue]);

  // Keep queued prompts in sync with live portal_queue SSE events.
  const latestQueuePayload = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "portal_queue") {
        const q = (events[i].payload as { queued?: QueuedPrompt[] })?.queued;
        if (Array.isArray(q)) return q;
      }
    }
    return null;
  }, [events]);
  useEffect(() => {
    if (latestQueuePayload) setQueued(latestQueuePayload);
  }, [latestQueuePayload]);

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
    const targetId = session.id;
    api
      .sessionUserQuestions(targetId)
      .then((r) => {
        if (activeSessionIdRef.current === targetId) setPendingQuestions(r.questions);
      })
      .catch(() => {});
  }, [session.id]);

  useEffect(() => {
    setPendingQuestions([]);
    loadQuestions();
  }, [loadQuestions]);

  // 5s polling fallback while the session is running/active, in addition to SSE events.
  useEffect(() => {
    if (session.status !== "running") return;
    const t = setInterval(loadQuestions, 5000);
    return () => clearInterval(t);
  }, [session.status, loadQuestions]);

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
    // Jump on the first paint, glide afterwards — and NEVER yank the user if
    // they scrolled up to read earlier messages (`following === false`).
    if (!following) return;
    bottomRef.current?.scrollIntoView({ behavior: settled.current ? "smooth" : "auto" });
    settled.current = true;
  }, [items.length, events.length, following]);

  // Preserve viewport position when prepending earlier messages.
  useLayoutEffect(() => {
    const anchor = prevScrollAnchorRef.current;
    const el = scrollRef.current;
    if (!anchor || !el) return;
    const delta = el.scrollHeight - anchor.height;
    if (delta > 0) {
      el.scrollTop = anchor.top + delta;
    }
    prevScrollAnchorRef.current = null;
  }, [events.length]);

  const onTranscriptScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distFromBottom > 60 && following) {
      setFollowing(false);
    } else if (distFromBottom <= 24 && !following) {
      setFollowing(true);
    }
  };

  const jumpToLatest = () => {
    setFollowing(true);
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  // Auto-grow composer textarea unless user manually dragged a custom height.
  useLayoutEffect(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    if (composerHeight !== null) {
      ta.style.height = `${composerHeight}px`;
      return;
    }
    ta.style.height = "auto";
    ta.style.height = `${Math.min(Math.max(ta.scrollHeight, 52), 220)}px`;
  }, [input, composerHeight]);

  const dragComposerHeight = (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const startY = e.clientY;
    const startH = textareaRef.current?.getBoundingClientRect().height ?? 72;
    let latest = startH;
    const move = (ev: PointerEvent) => {
      const maxH = Math.min(480, Math.round(window.innerHeight * 0.5));
      latest = Math.round(Math.min(Math.max(startH + (startY - ev.clientY), 56), maxH));
      setComposerHeight(latest);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      try {
        localStorage.setItem(COMPOSER_HEIGHT_KEY, String(latest));
      } catch {
        // ignore
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const resetComposerHeight = () => {
    setComposerHeight(null);
    try {
      localStorage.removeItem(COMPOSER_HEIGHT_KEY);
    } catch {
      // ignore
    }
  };

  const handleLoadEarlier = async () => {
    if (loadingEarlier || !onLoadEarlier) return;
    const el = scrollRef.current;
    if (el) {
      prevScrollAnchorRef.current = { height: el.scrollHeight, top: el.scrollTop };
    }
    try {
      const loaded = await onLoadEarlier();
      if (!loaded) {
        prevScrollAnchorRef.current = null;
      }
    } catch {
      prevScrollAnchorRef.current = null;
    }
  };

  const submitEditMessage = async (seq: number, text: string) => {
    const cleaned = text.trim();
    if (!cleaned || msgBusy) return;
    setMsgBusy(true);
    setSendError(null);
    try {
      await api.editMessage(session.id, seq, cleaned);
      setEditingMsgSeq(null);
      setEditingMsgText("");
      setFollowing(true);
    } catch (e) {
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setMsgBusy(false);
    }
  };

  const confirmDeleteMessage = async () => {
    if (pendingDeleteSeq === null || msgBusy) return;
    const seq = pendingDeleteSeq;
    setPendingDeleteSeq(null);
    setMsgBusy(true);
    setSendError(null);
    try {
      await api.deleteMessage(session.id, seq);
    } catch (e) {
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setMsgBusy(false);
    }
  };

  const copyReply = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedReplyId(id);
      window.setTimeout(() => setCopiedReplyId((cur) => (cur === id ? null : cur)), 1600);
    } catch {
      // clipboard unavailable
    }
  };

  // Clear pending unsent media when switching chats, revoking object URLs.
  useEffect(() => {
    return () => {
      for (const m of pendingMediaRef.current) {
        URL.revokeObjectURL(m.previewUrl);
      }
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    uploadAbortRef.current = controller;
    prevScrollAnchorRef.current = null;
    setPendingMedia((prev) => {
      for (const m of prev) URL.revokeObjectURL(m.previewUrl);
      return [];
    });
    return () => {
      controller.abort();
    };
  }, [session.id]);

  const attachFiles = useCallback(
    async (incoming: FileList | File[]) => {
      const files = Array.from(incoming);
      if (!files.length) return;
      setSendError(null);

      const supported: File[] = [];
      const rejected: string[] = [];
      for (const f of files) {
        if (!isSupportedMediaFile(f)) {
          rejected.push(f.name || f.type || "unsupported file");
          continue;
        }
        if (f.size > MAX_MEDIA_BYTES) {
          rejected.push(`${f.name || "file"} (exceeds 25 MB)`);
          continue;
        }
        supported.push(f);
      }

      if (rejected.length > 0 && supported.length === 0) {
        setSendError(
          `Unsupported or too-large media: ${rejected.join(", ")}. Supported: PNG, JPEG, WebP, GIF, MP4, WebM (max 25 MB).`
        );
        return;
      }

      const available = MAX_ATTACHMENTS - pendingMediaRef.current.length;
      if (available <= 0) {
        setSendError(`At most ${MAX_ATTACHMENTS} media attachments per message.`);
        return;
      }
      const batch = supported.slice(0, available);
      if (supported.length > available) {
        setSendError(`Only the first ${available} file(s) were added (max ${MAX_ATTACHMENTS} per message).`);
      } else if (rejected.length > 0) {
        setSendError(`Skipped unsupported/large file(s): ${rejected.join(", ")}`);
      }

      const targetSessionId = session.id;
      const signal = uploadAbortRef.current?.signal;
      const isStale = () => Boolean(signal?.aborted) || activeSessionIdRef.current !== targetSessionId;
      await Promise.all(
        batch.map(async (file) => {
          const localId = `m-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
          const kind = mediaKindForFile(file);
          const filename = defaultMediaFilename(file);
          const previewUrl = URL.createObjectURL(file);

          setPendingMedia((prev) => [
            ...prev,
            { localId, status: "uploading", name: filename, kind, previewUrl },
          ]);

          try {
            const dataUrl = await readFileAsDataUrl(file);
            if (isStale()) {
              URL.revokeObjectURL(previewUrl);
              return;
            }
            const res = await api.uploadSessionMedia(targetSessionId, dataUrl, filename);
            if (isStale()) {
              URL.revokeObjectURL(previewUrl);
              api.deleteMedia(res.item.id).catch(() => {});
              return;
            }
            setPendingMedia((prev) =>
              prev.map((entry) =>
                entry.localId === localId
                  ? { localId, status: "ready", item: res.item, previewUrl }
                  : entry
              )
            );
          } catch (e) {
            URL.revokeObjectURL(previewUrl);
            if (isStale()) return;
            setPendingMedia((prev) => prev.filter((entry) => entry.localId !== localId));
            setSendError(e instanceof Error ? e.message : String(e));
          }
        })
      );
    },
    [session.id]
  );

  const removePendingMedia = useCallback((localId: string) => {
    setPendingMedia((prev) => {
      const target = prev.find((m) => m.localId === localId);
      if (target) {
        URL.revokeObjectURL(target.previewUrl);
        if (target.status === "ready") {
          api.deleteMedia(target.item.id).catch(() => {});
        }
      }
      return prev.filter((m) => m.localId !== localId);
    });
  }, []);

  const handlePaste = useCallback(
    (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
      const dt = e.clipboardData;
      if (!dt) return;
      const mediaFiles: File[] = [];
      if (dt.items && dt.items.length > 0) {
        for (const item of Array.from(dt.items)) {
          if (
            item.kind === "file" &&
            (item.type.startsWith("image/") || item.type.startsWith("video/"))
          ) {
            const file = item.getAsFile();
            if (file) mediaFiles.push(file);
          }
        }
      } else if (dt.files && dt.files.length > 0) {
        for (const file of Array.from(dt.files)) {
          if (isSupportedMediaFile(file)) mediaFiles.push(file);
        }
      }
      if (mediaFiles.length > 0) {
        if (!dt.getData("text/plain")) {
          e.preventDefault();
        }
        void attachFiles(mediaFiles);
      }
    },
    [attachFiles]
  );

  const readyMedia = useMemo(
    () =>
      pendingMedia.filter(
        (m): m is Extract<PendingMedia, { status: "ready" }> => m.status === "ready"
      ),
    [pendingMedia]
  );
  const uploadingMedia = useMemo(
    () => pendingMedia.some((m) => m.status === "uploading"),
    [pendingMedia]
  );

  const send = async () => {
    const msg = input.trim();
    if (sending || uploadingMedia || (!msg && readyMedia.length === 0)) return;

    // Some builtins are UI, not prompts: /model opens the picker the pill uses,
    // /settings opens the modal. Sending them to pi would just be a chat line.
    if (readyMedia.length === 0) {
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
    }

    const mediaSnapshot = readyMedia;
    setSending(true);
    setSendError(null);
    setInput("");
    setPendingMedia([]);
    try {
      const opts: { voice?: boolean; deliver?: "steer" | "followUp"; mediaIds?: string[] } = {};
      if (voiceMode) opts.voice = true;
      if (running) opts.deliver = deliverMode;
      if (mediaSnapshot.length > 0) {
        opts.mediaIds = mediaSnapshot.map((m) => m.item.id);
      }
      await onSend(msg, Object.keys(opts).length ? opts : undefined);
      for (const m of mediaSnapshot) URL.revokeObjectURL(m.previewUrl);
    } catch (e) {
      setInput(msg);
      setPendingMedia(mediaSnapshot);
      setSendError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  const openPanels: DockablePanel[] = [];
  const activeSemanticNodeIds = useMemo(() => {
    const out: string[] = [];
    const seen = new Set<string>();
    const add = (id: unknown) => {
      if (typeof id === "string" && id && !seen.has(id) && out.length < 40) {
        seen.add(id);
        out.push(id);
      }
    };
    for (let i = events.length - 1; i >= 0 && out.length < 40; i--) {
      const ev = events[i];
      if (ev.type !== "tool_execution_end") continue;
      const p = (ev.payload ?? {}) as Record<string, any>;
      const tname = String(p.toolName ?? p.name ?? "");
      if (!tname.startsWith("semantic_")) continue;
      const d = p.result?.details;
      if (!d || typeof d !== "object") continue;
      add(d.anchor?.id);
      add(d.from?.id);
      add(d.to?.id);
      for (const arr of [d.hits, d.nodes, d.outgoing, d.incoming, d.turns]) {
        if (Array.isArray(arr)) {
          for (const item of arr) {
            add(item?.id);
            if (Array.isArray(item?.linkedSymbols)) {
              for (const sym of item.linkedSymbols) add(sym?.id);
            }
          }
        }
      }
    }
    return out;
  }, [events]);
  if (watching) {
    openPanels.push({
      id: "browser",
      label: "Browser",
      extraActions: (
        <button
          type="button"
          onClick={() => browserPane.current?.requestFullscreen?.()}
          className="rounded px-1.5 py-0.5 text-[11px] text-fg-faint transition hover:text-fg"
        >
          Fullscreen
        </button>
      ),
      onClose: () => setWatching(false),
      content: (
        <div ref={browserPane} className="flex min-h-0 flex-1 flex-col bg-black">
          <iframe
            src="/browser-ui/"
            title="The agent's browser"
            className="min-h-0 flex-1 border-0"
            allow="clipboard-read; clipboard-write; fullscreen"
          />
        </div>
      ),
    });
  }
  if (terminal) {
    openPanels.push({
      id: "terminal",
      label: "Terminal",
      subtitle: session.workspace,
      onClose: () => setTerminal(false),
      content: (
        <div className="min-h-0 flex-1">
          <TerminalPanel sessionId={session.id} />
        </div>
      ),
    });
  }
  if (filesOpen) {
    openPanels.push({
      id: "files",
      label: "Files",
      onClose: () => setFilesOpen(false),
      content: (
        <FilesPanel
          sessionId={session.id}
          workspace={session.workspace}
          events={events}
          requestedFile={requestedFile}
          onClose={() => setFilesOpen(false)}
        />
      ),
    });
  }
  if (gitOpen) {
    openPanels.push({
      id: "git",
      label: "Git",
      onClose: () => setGitOpen(false),
      content: (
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
      ),
    });
  }
  if (subagentsOpen && isTopLevel) {
    openPanels.push({
      id: "subagents",
      label: "Subagents",
      onClose: () => setSubagentsOpen(false),
      content: (
        <SubagentsPanel
          sessionId={session.id}
          items={subagentItems}
          pool={subagentPool}
          agents={agents}
          onOpenChat={(id) => onOpenSession?.(id)}
          onRefresh={loadSubagents}
          onClose={() => setSubagentsOpen(false)}
        />
      ),
    });
  }
  if (kanbanOpen) {
    openPanels.push({
      id: "kanban",
      label: "Kanban",
      onClose: () => setKanbanOpen(false),
      content: (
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
      ),
    });
  }
  if (semanticOpen) {
    openPanels.push({
      id: "semantic",
      label: "Vector Space",
      subtitle: session.workspace,
      onClose: () => setSemanticOpen(false),
      content: (
        <div className="flex min-h-0 flex-1 flex-col">
          {semanticError && (
            <div className="mx-3 mt-2 flex items-center justify-between rounded-lg border border-danger/30 bg-danger/10 px-2.5 py-1.5 text-xs text-danger">
              <span>{semanticError}</span>
              <button
                type="button"
                onClick={() => setSemanticError(null)}
                className="ml-2 hover:opacity-75"
              >
                ×
              </button>
            </div>
          )}
          <VectorSpaceExplorer
            workspace={session.workspace}
            sessionId={session.id}
            compact
            activeNodeIds={activeSemanticNodeIds}
            requestedNode={requestedSemanticNode}
            onOpenFile={(relPath) => {
              setRequestedFile((prev) => ({ path: relPath, seq: (prev?.seq ?? 0) + 1 }));
              setFilesOpen(true);
            }}
            onError={setSemanticError}
          />
        </div>
      ),
    });
  }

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
            type="button"
            onClick={() => setSemanticOpen((v) => !v)}
            title={semanticOpen ? "Hide Vector Space panel" : "Explore workspace Vector Space & semantic memory"}
            aria-label="Vector Space"
            aria-expanded={semanticOpen}
            className={`rounded-lg border px-2 py-1 text-xs transition ${
              semanticOpen
                ? "border-accent/40 bg-accent/10 text-accent"
                : "border-line text-fg-muted hover:bg-fg/5 hover:text-fg"
            }`}
          >
            <LuCompass className="h-3.5 w-3.5" />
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

      <PanelDockShell panels={openPanels} hidden={voiceMode}>
      <div
        ref={scrollRef}
        onScroll={onTranscriptScroll}
        className="flex-1 overflow-y-auto px-4 py-6"
      >
        <div className="mx-auto w-full max-w-3xl space-y-3">
        {hasEarlier && (
          <div className="flex justify-center pb-2">
            <button
              onClick={handleLoadEarlier}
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
            const attachments = item.attachments ?? [];
            // Nothing but framing: the portal spoke, not a person. Drawing it as
            // a message bubble with no message in it reads as something broken.
            if (!text && attachments.length === 0) {
              return (
                <div key={item.id} className="flex flex-wrap justify-end gap-1">
                  {blocks.map((b, i) => (
                    <ContextChip key={i} label={b.label} body={b.body} />
                  ))}
                </div>
              );
            }
            const isEditing = editingMsgSeq === item.seq;
            const isQueuedItem = queued.some((q) => q.seq === item.seq);
            return (
              <div key={item.id} className="group/msg flex flex-col items-end">
                <div
                  className={`max-w-[80%] rounded-2xl rounded-br-md bg-accent/10 px-3.5 py-2 text-sm text-fg ring-1 ring-inset ring-accent/15 ${
                    isEditing ? "w-full" : ""
                  }`}
                >
                  {item.audio && (
                    <div
                      className="mb-1.5 flex items-center gap-1.5 text-[10px] font-medium tracking-wide text-accent"
                      title="Sent in voice mode"
                    >
                      <LuAudioLines size={13} aria-hidden="true" />
                      <span>Audio</span>
                    </div>
                  )}
                  {attachments.length > 0 && (
                    <div
                      className={`${text ? "mb-2" : ""} grid gap-1.5 ${
                        attachments.length > 1 ? "grid-cols-2" : "grid-cols-1"
                      }`}
                    >
                      {attachments.map((att) => (
                        <div
                          key={att.id}
                          className="overflow-hidden rounded-xl border border-line/70 bg-surface/80"
                        >
                          {att.kind === "video" ? (
                            <video
                              src={att.url}
                              controls
                              playsInline
                              preload="metadata"
                              className="max-h-64 w-full max-w-sm bg-black"
                            />
                          ) : (
                            <a
                              href={att.url}
                              target="_blank"
                              rel="noreferrer"
                              className="block bg-canvas"
                            >
                              <img
                                src={att.url}
                                alt={att.title || att.filename}
                                loading="lazy"
                                className={`w-full object-contain ${
                                  attachments.length > 1 ? "max-h-44" : "max-h-64 max-w-sm"
                                }`}
                              />
                            </a>
                          )}
                          <div className="flex items-center gap-1.5 border-t border-line/50 px-2 py-1 text-[10px] text-fg-faint">
                            <span className="min-w-0 flex-1 truncate" title={att.relPath || att.filename}>
                              {att.filename}
                            </span>
                            <a
                              href={att.url}
                              download={att.filename || true}
                              className="shrink-0 text-fg-subtle hover:text-fg"
                            >
                              Download
                            </a>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  {isEditing ? (
                    <div className="space-y-2">
                      <textarea
                        autoFocus
                        rows={3}
                        value={editingMsgText}
                        onChange={(e) => setEditingMsgText(e.target.value)}
                        onKeyDown={(e) => {
                          if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                            e.preventDefault();
                            void submitEditMessage(item.seq, editingMsgText);
                          } else if (e.key === "Escape") {
                            setEditingMsgSeq(null);
                          }
                        }}
                        className="w-full resize-y rounded-lg border border-line bg-surface px-2.5 py-1.5 text-sm text-fg outline-none focus:border-accent"
                      />
                      <div className="flex justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => setEditingMsgSeq(null)}
                          className="rounded-lg px-2.5 py-1 text-xs text-fg-muted hover:bg-fg/10"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={msgBusy || !editingMsgText.trim()}
                          onClick={() => void submitEditMessage(item.seq, editingMsgText)}
                          className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
                        >
                          {msgBusy ? "Sending…" : "Save & resend"}
                        </button>
                      </div>
                    </div>
                  ) : text ? (
                    <div className="whitespace-pre-wrap">{text}</div>
                  ) : null}
                  {blocks.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap justify-end gap-1">
                      {blocks.map((b, i) => (
                        <ContextChip key={i} label={b.label} body={b.body} />
                      ))}
                    </div>
                  )}
                </div>
                {!isEditing && !running && !isQueuedItem && item.seq > 0 && (
                  <div className="mt-0.5 flex items-center gap-0.5 opacity-0 transition group-hover/msg:opacity-100 focus-within:opacity-100">
                    <button
                      type="button"
                      disabled={msgBusy}
                      onClick={() => {
                        setEditingMsgSeq(item.seq);
                        setEditingMsgText(text);
                      }}
                      title="Edit and resend from here"
                      aria-label="Edit message"
                      className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                    >
                      <LuPencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={msgBusy}
                      onClick={() => void submitEditMessage(item.seq, text)}
                      title="Resend from here"
                      aria-label="Resend message"
                      className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                    >
                      <LuRotateCw className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={msgBusy}
                      onClick={() => setPendingDeleteSeq(item.seq)}
                      title="Delete this turn"
                      aria-label="Delete message"
                      className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-danger disabled:opacity-40"
                    >
                      <LuTrash2 className="h-3 w-3" />
                    </button>
                  </div>
                )}
              </div>
            );
          }
          if (item.kind === "assistant") {
            const cleanedText = (item.audio ? displaySpeechText(item.text, item.done) : item.text).replace(
              /<\/?think(ing)?>/gi,
              ""
            );
            return (
              <div key={item.id} className="group/reply max-w-[90%]">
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
                    <Streamdown
                      parseIncompleteMarkdown
                      shikiTheme={["github-light", "github-dark"]}
                      plugins={mermaid ? { mermaid } : undefined}
                      mermaid={mermaidOptions}
                      components={STREAMDOWN_COMPONENTS}
                    >
                      {cleanedText}
                    </Streamdown>
                  </div>
                )}
                {item.done && cleanedText && (
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void copyReply(item.id, cleanedText)}
                      title="Copy reply"
                      aria-label="Copy reply"
                      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-fg-faint opacity-0 transition hover:bg-fg/10 hover:text-fg group-hover/reply:opacity-100 focus:opacity-100"
                    >
                      {copiedReplyId === item.id ? (
                        <>
                          <LuCheck className="h-3 w-3 text-ok" />
                          <span>Copied</span>
                        </>
                      ) : (
                        <>
                          <LuCopy className="h-3 w-3" />
                          <span>Copy</span>
                        </>
                      )}
                    </button>
                    {item.stats && <ReplyStatsLine stats={item.stats} />}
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
            const media =
              item.status === "done" &&
              item.details?.media &&
              typeof item.details.media === "object" &&
              typeof item.details.media.url === "string"
                ? (item.details.media as {
                    kind?: string;
                    url: string;
                    title?: string;
                    filename?: string;
                    relPath?: string;
                  })
                : null;
            return (
              <div key={item.id}>
                <div className="flex items-center gap-2 py-0.5 font-mono text-[11px] text-fg-faint">
                  <span className={`shrink-0 ${tone}`}>
                    {item.status === "running" ? "◇" : item.status === "error" ? "✕" : "◆"}
                  </span>
                  <span className="shrink-0 text-fg-subtle">{item.name}</span>
                  {item.detail && <span className="truncate opacity-60">{item.detail}</span>}
                  {item.status === "done" && item.name.startsWith("semantic_") && (
                    <button
                      type="button"
                      onClick={() => setSemanticOpen(true)}
                      className="ml-auto shrink-0 rounded border border-line px-1.5 py-0.5 font-sans text-[10px] text-accent transition hover:border-accent/40 hover:bg-accent/10"
                    >
                      Vector Space
                    </button>
                  )}
                </div>
                {item.status === "done" && item.name.startsWith("semantic_") && item.details && (() => {
                  const chips: { id: string; name: string }[] = [];
                  const seenChip = new Set<string>();
                  const pushChip = (obj: any) => {
                    if (obj && typeof obj.id === "string" && !seenChip.has(obj.id) && chips.length < 6) {
                      seenChip.add(obj.id);
                      chips.push({ id: obj.id, name: String(obj.name || obj.id) });
                    }
                  };
                  for (const arr of [
                    item.details.hits,
                    item.details.nodes,
                    item.details.outgoing,
                    item.details.incoming,
                    item.details.turns,
                  ]) {
                    if (Array.isArray(arr)) arr.forEach(pushChip);
                  }
                  if (!chips.length) return null;
                  return (
                    <div className="mt-0.5 flex flex-wrap gap-1 pl-4">
                      {chips.map((c) => (
                        <button
                          key={c.id}
                          type="button"
                          onClick={() => {
                            setRequestedSemanticNode((prev) => ({ id: c.id, seq: (prev?.seq ?? 0) + 1 }));
                            setSemanticOpen(true);
                          }}
                          title={`Inspect ${c.name} in Vector Space`}
                          className="rounded border border-line bg-surface/60 px-1.5 py-0.5 font-mono text-[10px] text-fg-muted transition hover:border-accent/40 hover:text-accent"
                        >
                          <span className="text-accent">{c.id}</span> {c.name}
                        </button>
                      ))}
                    </div>
                  );
                })()}
                {media && (
                  <div className="mt-1.5 max-w-md overflow-hidden rounded-xl border border-line bg-surface/70">
                    {media.kind === "video" ? (
                      <video
                        src={media.url}
                        controls
                        playsInline
                        preload="metadata"
                        className="max-h-72 w-full bg-black"
                      />
                    ) : (
                      <a href={media.url} target="_blank" rel="noreferrer" className="block bg-canvas">
                        <img
                          src={media.url}
                          alt={media.title || media.filename || "Generated image"}
                          loading="lazy"
                          className="max-h-72 w-full object-contain"
                        />
                      </a>
                    )}
                    <div className="flex items-center gap-2 border-t border-line/70 px-3 py-1.5 text-xs text-fg-muted">
                      <span className="min-w-0 flex-1 truncate">{media.title || media.filename}</span>
                      {media.relPath && (
                        <span className="shrink-0 font-mono text-[10px] text-fg-faint">
                          {media.relPath}
                        </span>
                      )}
                      <a
                        href={media.url}
                        download={media.filename || true}
                        className="shrink-0 rounded border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:text-fg"
                      >
                        Download
                      </a>
                    </div>
                  </div>
                )}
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

      {!following && (
        <div className="pointer-events-none sticky bottom-2 z-10 -mt-10 flex justify-center">
          <button
            type="button"
            onClick={jumpToLatest}
            className="pointer-events-auto inline-flex items-center gap-1.5 rounded-full border border-line bg-surface/95 px-3 py-1 text-xs text-fg shadow-pop backdrop-blur transition hover:border-accent/40 hover:text-accent"
          >
            {running && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />}
            <LuArrowDown className="h-3.5 w-3.5" />
            <span>{running ? "Follow live output" : "Jump to latest"}</span>
          </button>
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes("Files")) {
            e.preventDefault();
            if (!dragOver) setDragOver(true);
          }
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            setDragOver(false);
          }
        }}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
            void attachFiles(e.dataTransfer.files);
          }
        }}
        className="px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2 sm:px-6 sm:pb-5"
      >
        <div
          className={`prompt-shell relative mx-auto w-full max-w-3xl transition ${
            dragOver ? "ring-2 ring-accent/60" : ""
          }`}
        >
        <input
          ref={fileInputRef}
          type="file"
          accept={MEDIA_ACCEPT}
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files && e.target.files.length > 0) {
              void attachFiles(e.target.files);
            }
            e.target.value = "";
          }}
        />
        <div
          onPointerDown={dragComposerHeight}
          onDoubleClick={resetComposerHeight}
          title="Drag to resize composer (double-click to reset)"
          className="group/grip -mt-1 mb-0.5 flex h-2.5 cursor-row-resize items-center justify-center"
        >
          <span className="h-1 w-10 rounded-full bg-line transition group-hover/grip:bg-accent/50" />
        </div>
        {queued.length > 0 && (
          <div className="mb-2 rounded-xl border border-line bg-raised/50 px-3 py-2 text-xs">
            <div className="mb-1.5 flex items-center justify-between text-[11px] text-fg-subtle">
              <span className="font-medium">Queued ({queued.length})</span>
              <span className="text-fg-faint">Edit, send now, or remove before pi reads it</span>
            </div>
            <ul className="space-y-1.5">
              {queued.map((q) => {
                const isEd = editingQueueSeq === q.seq;
                return (
                  <li
                    key={q.seq}
                    className="rounded-lg border border-line/70 bg-surface/70 px-2.5 py-1.5"
                  >
                    {isEd ? (
                      <div className="space-y-1.5">
                        <textarea
                          autoFocus
                          rows={2}
                          value={editingQueueText}
                          onChange={(e) => setEditingQueueText(e.target.value)}
                          className="w-full resize-y rounded border border-line bg-canvas px-2 py-1 text-xs text-fg outline-none focus:border-accent"
                        />
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              setEditingQueueDeliver((d) => (d === "steer" ? "followUp" : "steer"))
                            }
                            className="rounded border border-line px-2 py-0.5 text-[10px] text-fg-muted hover:text-fg"
                          >
                            {editingQueueDeliver === "steer" ? "Steer" : "Queue"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingQueueSeq(null)}
                            className="ml-auto rounded px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10"
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            disabled={queueBusy || !editingQueueText.trim()}
                            onClick={async () => {
                              setQueueBusy(true);
                              setSendError(null);
                              try {
                                const res = await api.editQueuedPrompt(
                                  session.id,
                                  q.seq,
                                  editingQueueText,
                                  editingQueueDeliver
                                );
                                setQueued(res.queued);
                                setEditingQueueSeq(null);
                              } catch (e) {
                                setSendError(e instanceof Error ? e.message : String(e));
                              } finally {
                                setQueueBusy(false);
                              }
                            }}
                            className="rounded bg-accent px-2 py-0.5 text-[11px] font-medium text-white disabled:opacity-40"
                          >
                            Save
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2">
                        <span
                          className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                            q.deliver === "steer"
                              ? "bg-warn/15 text-warn"
                              : "bg-accent/12 text-accent"
                          }`}
                        >
                          {q.deliver === "steer" ? "Steer" : "Queue"}
                        </span>
                        <span className="min-w-0 flex-1 truncate text-fg">{q.message}</span>
                        <button
                          type="button"
                          disabled={queueBusy}
                          title="Edit queued prompt"
                          onClick={() => {
                            setEditingQueueSeq(q.seq);
                            setEditingQueueText(q.message);
                            setEditingQueueDeliver(q.deliver);
                          }}
                          className="rounded p-1 text-fg-subtle hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                        >
                          <LuPencil className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          disabled={queueBusy}
                          title="Stop current turn and send this now"
                          onClick={async () => {
                            setQueueBusy(true);
                            setSendError(null);
                            try {
                              const res = await api.sendQueuedPromptNow(session.id, q.seq);
                              setQueued(res.queued);
                            } catch (e) {
                              setSendError(e instanceof Error ? e.message : String(e));
                            } finally {
                              setQueueBusy(false);
                            }
                          }}
                          className="rounded p-1 text-fg-subtle hover:bg-fg/10 hover:text-accent disabled:opacity-40"
                        >
                          <LuPlay className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          disabled={queueBusy}
                          title="Remove from queue"
                          onClick={async () => {
                            setQueueBusy(true);
                            setSendError(null);
                            try {
                              const res = await api.removeQueuedPrompt(session.id, q.seq);
                              setQueued(res.queued);
                            } catch (e) {
                              setSendError(e instanceof Error ? e.message : String(e));
                            } finally {
                              setQueueBusy(false);
                            }
                          }}
                          className="rounded p-1 text-fg-subtle hover:bg-fg/10 hover:text-danger disabled:opacity-40"
                        >
                          <LuX className="h-3 w-3" />
                        </button>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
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
        {pendingMedia.length > 0 && (
          <div className="mb-2 flex flex-wrap items-center gap-2 px-1">
            {pendingMedia.map((m) => {
              const kind = m.status === "ready" ? m.item.kind : m.kind;
              const name = m.status === "ready" ? m.item.filename : m.name;
              return (
                <div
                  key={m.localId}
                  title={name}
                  className="group/att relative h-16 w-16 overflow-hidden rounded-xl border border-line bg-canvas"
                >
                  {kind === "video" ? (
                    <div className="relative h-full w-full bg-black">
                      <video
                        src={m.previewUrl}
                        muted
                        playsInline
                        preload="metadata"
                        className="h-full w-full object-cover opacity-85"
                      />
                      <span className="pointer-events-none absolute bottom-1 left-1 rounded bg-black/70 px-1 py-0.5 text-[9px] text-white">
                        <LuFilm className="h-2.5 w-2.5" />
                      </span>
                    </div>
                  ) : (
                    <img
                      src={m.previewUrl}
                      alt={name}
                      className="h-full w-full object-cover"
                    />
                  )}
                  {m.status === "uploading" && (
                    <div className="absolute inset-0 grid place-items-center bg-black/50 text-white">
                      <LuLoader className="h-4 w-4 animate-spin" />
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => removePendingMedia(m.localId)}
                    aria-label={`Remove ${name}`}
                    title="Remove attachment"
                    className="absolute right-1 top-1 grid h-5 w-5 place-items-center rounded-full bg-black/70 text-white transition hover:bg-danger"
                  >
                    <LuX className="h-3 w-3" />
                  </button>
                </div>
              );
            })}
          </div>
        )}
        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            if (sendError) setSendError(null);
          }}
          onPaste={handlePaste}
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
              : "Describe the task… (paste or drop images & videos)"
          }
          aria-label="Message"
          className="prompt-input resize-none"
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
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={pendingMedia.length >= MAX_ATTACHMENTS}
                title="Attach images or videos (or paste / drop)"
                aria-label="Attach media"
                className="rounded-lg p-1.5 text-fg-subtle transition hover:bg-fg/5 hover:text-fg disabled:opacity-40"
              >
                <LuImagePlus className="h-4 w-4" />
              </button>
              <VoiceControl canvasOpen={canvasOpen} onCanvasMinimize={()=>setCanvasOpen(false)} onCanvasToggle={()=>setCanvasOpen(value=>!value)} key={session.id} sessionId={session.id} items={items} running={running} onSend={onSend} onAbort={onAbort} stageTarget={voiceHost} onModeChange={setVoiceMode} title={session.title} browserAvailable={browserUp} browserActivity={latestBrowserActivity(events)} terminalActivity={latestTerminalActivity(events)} toolEvents={events} />
              {running && !input.trim() && pendingMedia.length === 0 ? <button type="button" aria-label="Stop generation" title="Stop generation" onClick={onAbort} className="prompt-action prompt-stop">
                <LuSquare aria-hidden className="h-4 w-4" fill="currentColor" />
              </button> : <button type="submit" aria-label="Send message" title={running ? 'Send follow-up' : 'Send message'} disabled={sending || uploadingMedia || (!input.trim() && readyMedia.length === 0)}
                className="prompt-action prompt-send">
                <LuArrowUp aria-hidden className="h-5 w-5" />
              </button>}
            </>}
          />
        </div>
      </form>
      </PanelDockShell>

      {pendingDeleteSeq !== null && (
        <ConfirmDialog
          title="Delete this turn?"
          message="This removes your message and the agent's response from the conversation history."
          confirmLabel="Delete turn"
          onCancel={() => setPendingDeleteSeq(null)}
          onConfirm={() => void confirmDeleteMessage()}
        />
      )}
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
