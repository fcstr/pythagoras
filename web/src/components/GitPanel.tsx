import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  LuArchive,
  LuArrowDownToLine,
  LuArrowLeft,
  LuArrowUpFromLine,
  LuCheck,
  LuChevronDown,
  LuChevronRight,
  LuCopy,
  LuExternalLink,
  LuFolderOpen,
  LuGitBranch,
  LuGitCommitHorizontal,
  LuGitMerge,
  LuGitPullRequest,
  LuHistory,
  LuMinus,
  LuPlus,
  LuRefreshCw,
  LuRotateCcw,
  LuTrash2,
  LuTriangleAlert,
  LuX,
} from "react-icons/lu";
import {
  ApiError,
  api,
  type GitBranchList,
  type GitChangedFile,
  type GitCommitDetail,
  type GitCommitSummary,
  type GitDiffResult,
  type GitPrDetail,
  type GitPrList,
  type GitRepoInfo,
  type GitStatus,
  type PortalEvent,
} from "../api";
import { DiffViewer } from "./DiffViewer";
import { ConfirmDialog } from "./Modal";

type GitTab = "changes" | "history" | "branches" | "prs";

const CODE_TONE: Record<string, string> = {
  M: "text-warn",
  A: "text-emerald-500",
  D: "text-danger",
  R: "text-accent",
  U: "text-emerald-500",
  C: "text-accent",
};

function repoPrefKey(sessionId: string): string {
  return `pythagoras.git.repo.${sessionId}`;
}

function commitDraftKey(sessionId: string): string {
  return `pythagoras.git.commitDraft.${sessionId}`;
}

function shortDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

export function GitPanel({
  sessionId,
  events,
  running,
  onOpenFile,
  onClose,
}: {
  sessionId: string;
  events: PortalEvent[];
  running: boolean;
  onOpenFile?: (workspaceRelPath: string) => void;
  onClose: () => void;
}) {
  const [repos, setRepos] = useState<GitRepoInfo[]>([]);
  const [selectedRepo, setSelectedRepo] = useState<string>(
    () => localStorage.getItem(repoPrefKey(sessionId)) || ".",
  );
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "info" | "error"; text: string } | null>(null);

  const [tab, setTab] = useState<GitTab>("changes");

  // Commit composer (persisted per chat in sessionStorage)
  const [commitMsg, setCommitMsg] = useState(
    () => sessionStorage.getItem(commitDraftKey(sessionId)) || "",
  );
  const [amend, setAmend] = useState(false);
  const [stashesOpen, setStashesOpen] = useState(false);

  // Diff overlay
  const [diffView, setDiffView] = useState<{
    title: string;
    subtitle?: string;
    path?: string;
    staged?: boolean;
    commit?: string;
    base?: string;
    stash?: string;
    inConflict?: boolean;
    fromWorkingTree?: boolean;
    result: GitDiffResult | null;
    loading: boolean;
    error: string | null;
  } | null>(null);

  // History & Compare state
  const [commits, setCommits] = useState<GitCommitSummary[]>([]);
  const [hasMoreCommits, setHasMoreCommits] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [selectedCommit, setSelectedCommit] = useState<GitCommitDetail | null>(null);
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareBase, setCompareBase] = useState("");
  const [compareData, setCompareData] = useState<{
    base: string;
    commits: GitCommitSummary[];
    files: GitChangedFile[];
  } | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  // Branches state
  const [branches, setBranches] = useState<GitBranchList | null>(null);
  const [branchFilter, setBranchFilter] = useState("");
  const [newBranchName, setNewBranchName] = useState("");
  const [confirmDeleteBranch, setConfirmDeleteBranch] = useState<{
    name: string;
    force: boolean;
    reason?: string;
  } | null>(null);

  // PRs state
  const [prState, setPrState] = useState<"open" | "merged" | "closed" | "all">("open");
  const [prList, setPrList] = useState<GitPrList | null>(null);
  const [loadingPrs, setLoadingPrs] = useState(false);
  const [selectedPr, setSelectedPr] = useState<GitPrDetail | null>(null);
  const [createPrOpen, setCreatePrOpen] = useState(false);
  const [prTitle, setPrTitle] = useState("");
  const [prBody, setPrBody] = useState("");
  const [prBase, setPrBase] = useState("");
  const [prDraft, setPrDraft] = useState(false);
  const [prCommentText, setPrCommentText] = useState("");
  const [mergeMethod, setMergeMethod] = useState<"squash" | "merge" | "rebase">("squash");
  const [deleteAfterMerge, setDeleteAfterMerge] = useState(true);
  const [confirmMergePr, setConfirmMergePr] = useState<number | null>(null);

  // Confirmation dialogs for discard / drop stash
  const [confirmDiscard, setConfirmDiscard] = useState<{
    label: string;
    paths?: string[];
    all?: boolean;
  } | null>(null);
  const [confirmDropStash, setConfirmDropStash] = useState<string | null>(null);

  const repoArg = selectedRepo && selectedRepo !== "." ? selectedRepo : undefined;
  const workspacePathFor = useCallback(
    (relFile: string) => (repoArg ? `${repoArg}/${relFile}` : relFile),
    [repoArg],
  );

  // Reset per-chat state when switching chats
  useEffect(() => {
    setSelectedRepo(localStorage.getItem(repoPrefKey(sessionId)) || ".");
    setCommitMsg(sessionStorage.getItem(commitDraftKey(sessionId)) || "");
    setDiffView(null);
    setSelectedCommit(null);
    setSelectedPr(null);
    setNotice(null);
  }, [sessionId]);

  const loadReposAndStatus = useCallback(
    async (explicitRepo?: string) => {
      try {
        const r = await api.gitRepos(sessionId);
        setRepos(r.repos);
        const saved = explicitRepo ?? localStorage.getItem(repoPrefKey(sessionId));
        const chosen =
          saved && r.repos.some((x) => x.path === saved) ? saved : r.current || ".";
        setSelectedRepo(chosen);
        const st = await api.gitStatus(sessionId, chosen === "." ? undefined : chosen);
        setStatus(st);
      } catch (e) {
        setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
      } finally {
        setLoading(false);
      }
    },
    [sessionId],
  );

  const refreshStatus = useCallback(async () => {
    try {
      const st = await api.gitStatus(sessionId, repoArg);
      setStatus(st);
    } catch (e) {
      setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
    }
  }, [sessionId, repoArg]);

  useEffect(() => {
    setLoading(true);
    void loadReposAndStatus();
  }, [loadReposAndStatus]);

  // Reload status when user changes repo dropdown
  const handleSelectRepo = (next: string) => {
    setSelectedRepo(next);
    localStorage.setItem(repoPrefKey(sessionId), next);
    setDiffView(null);
    setSelectedCommit(null);
    setSelectedPr(null);
    setCompareData(null);
    api
      .gitStatus(sessionId, next === "." ? undefined : next)
      .then(setStatus)
      .catch((e) => setNotice({ tone: "error", text: String(e) }));
  };

  // Auto-refresh on agent file mutations / turn completion + 8s poll while running
  const lastRefreshSeqRef = useRef(0);
  const agentTriggerSeq = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const ev = events[i];
      if (ev.type === "agent_end" || ev.type === "turn_end" || ev.type === "tool_execution_end") {
        return ev.seq;
      }
    }
    return 0;
  }, [events]);

  useEffect(() => {
    if (agentTriggerSeq && agentTriggerSeq !== lastRefreshSeqRef.current) {
      lastRefreshSeqRef.current = agentTriggerSeq;
      void refreshStatus();
    }
  }, [agentTriggerSeq, refreshStatus]);

  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      if (document.visibilityState === "visible") void refreshStatus();
    }, 8000);
    return () => clearInterval(t);
  }, [running, refreshStatus]);

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "visible") void refreshStatus();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, [refreshStatus]);

  // Load tab data lazily
  const loadHistory = useCallback(
    async (skip = 0) => {
      setLoadingHistory(true);
      try {
        const res = await api.gitLog(sessionId, { repo: repoArg, limit: 50, skip });
        setCommits((prev) => (skip === 0 ? res.commits : [...prev, ...res.commits]));
        setHasMoreCommits(res.more);
      } catch (e) {
        setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
      } finally {
        setLoadingHistory(false);
      }
    },
    [sessionId, repoArg],
  );

  const loadBranches = useCallback(async () => {
    try {
      const res = await api.gitBranches(sessionId, repoArg);
      setBranches(res);
    } catch (e) {
      setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
    }
  }, [sessionId, repoArg]);

  const loadPrs = useCallback(
    async (st = prState) => {
      setLoadingPrs(true);
      try {
        const res = await api.gitPrs(sessionId, { repo: repoArg, state: st });
        setPrList(res);
      } catch (e) {
        setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
      } finally {
        setLoadingPrs(false);
      }
    },
    [sessionId, repoArg, prState],
  );

  useEffect(() => {
    if (!status?.isRepo) return;
    if (tab === "history") void loadHistory(0);
    else if (tab === "branches") void loadBranches();
    else if (tab === "prs") void loadPrs(prState);
  }, [tab, status?.isRepo, repoArg, loadHistory, loadBranches, loadPrs, prState]);

  const runAction = async (label: string, fn: () => Promise<void>) => {
    if (busyAction) return;
    setBusyAction(label);
    setNotice(null);
    try {
      await fn();
    } catch (e) {
      setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusyAction(null);
    }
  };

  const openDiff = async (opts: {
    title: string;
    subtitle?: string;
    path?: string;
    staged?: boolean;
    commit?: string;
    base?: string;
    stash?: string;
    inConflict?: boolean;
    fromWorkingTree?: boolean;
  }) => {
    setDiffView({ ...opts, result: null, loading: true, error: null });
    try {
      const res = await api.gitDiff(sessionId, {
        repo: repoArg,
        path: opts.path,
        staged: opts.staged,
        commit: opts.commit,
        base: opts.base,
        stash: opts.stash,
      });
      setDiffView((prev) => (prev ? { ...prev, result: res, loading: false } : null));
    } catch (e) {
      setDiffView((prev) =>
        prev
          ? { ...prev, loading: false, error: e instanceof Error ? e.message : String(e) }
          : null,
      );
    }
  };

  const handleCommit = async () => {
    if (!status) return;
    const msg = commitMsg.trim();
    if (!msg && !amend) {
      setNotice({ tone: "error", text: "Enter a commit message." });
      return;
    }
    await runAction("Committing…", async () => {
      const res = await api.gitCommit(sessionId, {
        repo: repoArg,
        message: msg,
        amend,
        stageAll: status.staged.length === 0 && !amend,
      });
      setStatus(res.status);
      setCommitMsg("");
      setAmend(false);
      sessionStorage.removeItem(commitDraftKey(sessionId));
      setNotice({ tone: "info", text: res.output || "Committed changes." });
    });
  };

  const handleDeleteBranch = async (name: string, force: boolean) => {
    setConfirmDeleteBranch(null);
    if (busyAction) return;
    setBusyAction(`Deleting ${name}…`);
    setNotice(null);
    try {
      const res = await api.gitBranchAction(sessionId, {
        repo: repoArg,
        action: "delete",
        name,
        force,
      });
      setBranches(res.branches);
      setStatus(res.status);
      setNotice({ tone: "info", text: `Deleted branch "${name}".` });
    } catch (e) {
      if (e instanceof ApiError && e.code === "unmerged") {
        setConfirmDeleteBranch({ name, force: true, reason: e.message });
      } else {
        setNotice({ tone: "error", text: e instanceof Error ? e.message : String(e) });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const openCompare = async (baseOverride?: string) => {
    setCompareOpen(true);
    setCompareError(null);
    try {
      const res = await api.gitCompare(sessionId, { repo: repoArg, base: baseOverride || compareBase || undefined });
      setCompareBase(res.base);
      setCompareData(res);
    } catch (e) {
      setCompareData(null);
      setCompareError(e instanceof Error ? e.message : String(e));
    }
  };

  const openCreatePrForm = async () => {
    setCreatePrOpen(true);
    try {
      const cmp = await api.gitCompare(sessionId, { repo: repoArg });
      setPrBase(cmp.base.replace(/^origin\//, ""));
      if (!prTitle && cmp.commits.length === 1) {
        setPrTitle(cmp.commits[0].subject);
      } else if (!prTitle && cmp.commits.length > 1) {
        setPrTitle(status?.branch.replace(/[-_/]+/g, " ") || "");
        setPrBody(cmp.commits.map((c) => `- ${c.subject}`).join("\n"));
      }
    } catch {}
  };

  const totalChanged =
    (status?.conflicts.length ?? 0) +
    (status?.staged.length ?? 0) +
    (status?.unstaged.length ?? 0);

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-canvas">
      {/* Top Bar */}
      <div className="flex items-center gap-1.5 border-b border-line bg-surface px-2.5 py-1.5">
        <LuGitBranch className="h-3.5 w-3.5 shrink-0 text-accent" />
        <span className="text-[11px] font-medium text-fg">Git</span>

        {status?.isRepo && (
          <div className="ml-1 flex items-center gap-0.5 rounded-lg bg-canvas p-0.5 text-[11px]">
            {(
              [
                ["changes", "Changes", totalChanged > 0 ? totalChanged : undefined],
                ["history", "History", undefined],
                ["branches", "Branches", undefined],
                ["prs", "PRs", undefined],
              ] as const
            ).map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                onClick={() => {
                  setTab(key);
                  setDiffView(null);
                }}
                className={`rounded-md px-2 py-0.5 transition ${
                  tab === key
                    ? "bg-accent/15 font-medium text-accent"
                    : "text-fg-subtle hover:text-fg"
                }`}
              >
                {label}
                {count !== undefined && (
                  <span className="ml-1 text-[10px] tabular-nums opacity-80">{count}</span>
                )}
              </button>
            ))}
          </div>
        )}

        <div className="ml-auto flex items-center gap-0.5">
          <button
            type="button"
            disabled={Boolean(busyAction)}
            onClick={() => {
              void loadReposAndStatus(selectedRepo);
              if (tab === "history") void loadHistory(0);
              if (tab === "branches") void loadBranches();
              if (tab === "prs") void loadPrs(prState);
            }}
            title="Refresh Git status"
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:opacity-40"
          >
            <LuRefreshCw className={`h-3.5 w-3.5 ${busyAction ? "animate-spin" : ""}`} />
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Close Git panel"
            aria-label="Close Git panel"
            className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg"
          >
            <LuX className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Repo / Branch / Remote toolbar */}
      {!loading && (repos.length > 1 || status?.isRepo) && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface/40 px-2.5 py-1.5 text-[11px]">
          {repos.length > 1 && (
            <select
              aria-label="Repository"
              value={selectedRepo}
              onChange={(e) => handleSelectRepo(e.target.value)}
              className="max-w-[10rem] truncate rounded-md border border-line bg-canvas px-1.5 py-0.5 text-[11px] text-fg outline-none focus:border-accent"
            >
              {repos.map((r) => (
                <option key={r.path} value={r.path}>
                  {r.name}
                </option>
              ))}
            </select>
          )}

          {status?.isRepo && (
            <>
              <button
                type="button"
                onClick={() => {
                  setTab("branches");
                  setDiffView(null);
                }}
                title="Switch branch"
                className="inline-flex max-w-[10rem] items-center gap-1 truncate rounded-md bg-fg/8 px-2 py-0.5 font-mono text-[11px] text-fg hover:bg-fg/15"
              >
                <LuGitBranch className="h-3 w-3 shrink-0 text-accent" />
                <span className="truncate">{status.branch || "(unborn)"}</span>
              </button>

              {status.hasRemote && (
                <span className="text-[10px] text-fg-faint">
                  {status.upstream ? (
                    status.ahead === 0 && status.behind === 0 ? (
                      <span title={`Even with ${status.upstream}`}>✓</span>
                    ) : (
                      <span title={status.upstream}>
                        {status.ahead > 0 ? `↑${status.ahead}` : ""}
                        {status.ahead > 0 && status.behind > 0 ? " " : ""}
                        {status.behind > 0 ? `↓${status.behind}` : ""}
                      </span>
                    )
                  ) : (
                    <span>not published</span>
                  )}
                </span>
              )}

              {status.hasRemote && (
                <div className="ml-auto flex items-center gap-1">
                  <button
                    type="button"
                    disabled={Boolean(busyAction)}
                    onClick={() =>
                      void runAction("Fetching…", async () => {
                        const r = await api.gitFetch(sessionId, repoArg);
                        setStatus(r.status);
                        setNotice({ tone: "info", text: r.output || "Fetched." });
                      })
                    }
                    className="rounded-md border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                  >
                    Fetch
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busyAction)}
                    onClick={() =>
                      void runAction("Pulling…", async () => {
                        const r = await api.gitPull(sessionId, repoArg);
                        setStatus(r.status);
                        setNotice({ tone: "info", text: r.output || "Pulled." });
                      })
                    }
                    title="Pull (--ff-only)"
                    className="inline-flex items-center gap-0.5 rounded-md border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                  >
                    <LuArrowDownToLine className="h-2.5 w-2.5" />
                    Pull
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busyAction) || status.detached}
                    onClick={() =>
                      void runAction(status.upstream ? "Pushing…" : "Publishing…", async () => {
                        const r = await api.gitPush(sessionId, repoArg);
                        setStatus(r.status);
                        setNotice({ tone: "info", text: r.output || "Pushed." });
                      })
                    }
                    className="inline-flex items-center gap-0.5 rounded-md border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:bg-fg/10 hover:text-fg disabled:opacity-40"
                  >
                    <LuArrowUpFromLine className="h-2.5 w-2.5" />
                    {status.upstream ? "Push" : "Publish"}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Paused Merge/Rebase Banner */}
      {status?.isRepo && status.state !== "normal" && (
        <div className="flex flex-wrap items-center gap-2 border-b border-line bg-warn/15 px-3 py-2 text-xs text-warn">
          <LuTriangleAlert className="h-3.5 w-3.5 shrink-0" />
          <span className="flex-1 capitalize">
            {status.state} in progress
            {status.conflicts.length > 0
              ? ` (${status.conflicts.length} conflict${status.conflicts.length === 1 ? "" : "s"})`
              : " — ready to continue"}
          </span>
          <button
            type="button"
            disabled={Boolean(busyAction) || status.conflicts.length > 0}
            onClick={() =>
              void runAction("Continuing…", async () => {
                const r = await api.gitOperation(sessionId, { repo: repoArg, action: "continue" });
                setStatus(r.status);
                setNotice({ tone: "info", text: r.output || "Continued." });
              })
            }
            className="rounded-md bg-warn px-2 py-0.5 text-[11px] font-medium text-canvas disabled:opacity-40"
          >
            Continue
          </button>
          <button
            type="button"
            disabled={Boolean(busyAction)}
            onClick={() =>
              void runAction("Aborting…", async () => {
                const r = await api.gitOperation(sessionId, { repo: repoArg, action: "abort" });
                setStatus(r.status);
                setNotice({ tone: "info", text: r.output || "Aborted." });
              })
            }
            className="rounded-md border border-warn/40 px-2 py-0.5 text-[11px] text-warn hover:bg-warn/10 disabled:opacity-40"
          >
            Abort
          </button>
        </div>
      )}

      {/* Busy / Notice line */}
      {(busyAction || notice) && (
        <div
          className={`flex items-start justify-between gap-2 border-b border-line px-2.5 py-1.5 text-[11px] ${
            notice?.tone === "error"
              ? "bg-danger/10 text-danger"
              : "bg-accent/10 text-accent"
          }`}
        >
          <span className="min-w-0 whitespace-pre-wrap break-words">
            {busyAction || notice?.text}
          </span>
          {!busyAction && notice && (
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="shrink-0 opacity-75 hover:opacity-100"
            >
              ✕
            </button>
          )}
        </div>
      )}

      {/* Main Panel Body */}
      {loading ? (
        <div className="flex flex-1 items-center justify-center text-xs text-fg-faint">
          Checking repository…
        </div>
      ) : !status?.isRepo ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
          <LuGitBranch className="h-8 w-8 text-fg-faint" />
          <p className="max-w-xs text-xs text-fg-muted">
            This folder is not a git repository yet.
          </p>
          <button
            type="button"
            disabled={Boolean(busyAction)}
            onClick={() =>
              void runAction("Initializing repository…", async () => {
                const st = await api.gitInit(sessionId, repoArg);
                setStatus(st);
                await loadReposAndStatus(selectedRepo);
              })
            }
            className="rounded-lg bg-accent px-3.5 py-1.5 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-40"
          >
            Make it one (git init)
          </button>
        </div>
      ) : diffView ? (
        <DiffViewer
          title={diffView.title}
          subtitle={diffView.subtitle}
          result={diffView.result}
          loading={diffView.loading}
          error={diffView.error}
          canResolve={diffView.inConflict}
          canStage={Boolean(diffView.fromWorkingTree && !diffView.staged && diffView.path)}
          canUnstage={Boolean(diffView.fromWorkingTree && diffView.staged && diffView.path)}
          canDiscard={Boolean(diffView.fromWorkingTree && !diffView.staged && !diffView.inConflict && diffView.path)}
          onStage={
            diffView.path
              ? () =>
                  void runAction("Staging…", async () => {
                    const st = await api.gitStage(sessionId, { repo: repoArg, paths: [diffView.path!] });
                    setStatus(st);
                    setDiffView(null);
                  })
              : undefined
          }
          onUnstage={
            diffView.path
              ? () =>
                  void runAction("Unstaging…", async () => {
                    const st = await api.gitUnstage(sessionId, { repo: repoArg, paths: [diffView.path!] });
                    setStatus(st);
                    setDiffView(null);
                  })
              : undefined
          }
          onDiscard={
            diffView.path
              ? () => setConfirmDiscard({ label: diffView.path!, paths: [diffView.path!] })
              : undefined
          }
          onOpenInFiles={
            diffView.path && onOpenFile
              ? () => onOpenFile(workspacePathFor(diffView.path!))
              : undefined
          }
          onBack={() => setDiffView(null)}
        />
      ) : tab === "changes" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          {/* Commit composer */}
          <div className="space-y-2 border-b border-line bg-surface/40 p-2.5">
            <textarea
              rows={2}
              value={commitMsg}
              onChange={(e) => {
                setCommitMsg(e.target.value);
                sessionStorage.setItem(commitDraftKey(sessionId), e.target.value);
              }}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  void handleCommit();
                }
              }}
              placeholder={
                amend
                  ? "New commit message (leave empty to keep previous)…"
                  : "Commit message (Ctrl/⌘+Enter)…"
              }
              className="w-full resize-none rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
            />
            <div className="flex items-center justify-between gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-fg-muted">
                <input
                  type="checkbox"
                  checked={amend}
                  onChange={(e) => setAmend(e.target.checked)}
                  className="accent-accent"
                />
                Amend
              </label>
              <button
                type="button"
                disabled={
                  Boolean(busyAction) ||
                  status.conflicts.length > 0 ||
                  (!amend && totalChanged === 0) ||
                  (!amend && !commitMsg.trim())
                }
                onClick={() => void handleCommit()}
                className="rounded-lg bg-accent px-3 py-1 text-xs font-medium text-canvas transition hover:opacity-90 disabled:opacity-40"
              >
                {amend
                  ? "Amend commit"
                  : status.staged.length > 0
                    ? `Commit ${status.staged.length} staged`
                    : `Commit all ${status.unstaged.length}`}
              </button>
            </div>
          </div>

          {/* Changed files lists */}
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-2.5">
            {totalChanged === 0 && (
              <p className="py-6 text-center text-xs text-fg-faint">Working tree clean.</p>
            )}

            {/* Conflicts */}
            {status.conflicts.length > 0 && (
              <ChangeSection
                title={`Conflicts (${status.conflicts.length})`}
                tone="text-danger"
                files={status.conflicts}
                onClickFile={(f) =>
                  void openDiff({
                    title: f.path,
                    subtitle: "Unmerged conflict",
                    path: f.path,
                    inConflict: true,
                    fromWorkingTree: true,
                  })
                }
                renderActions={(f) => (
                  <>
                    <button
                      type="button"
                      title="Mark resolved (stage)"
                      onClick={() =>
                        void runAction("Marking resolved…", async () => {
                          setStatus(await api.gitStage(sessionId, { repo: repoArg, paths: [f.path] }));
                        })
                      }
                      className="rounded p-1 text-accent hover:bg-accent/15"
                    >
                      <LuCheck className="h-3 w-3" />
                    </button>
                    {onOpenFile && (
                      <button
                        type="button"
                        title="Open in Files"
                        onClick={() => onOpenFile(workspacePathFor(f.path))}
                        className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                      >
                        <LuFolderOpen className="h-3 w-3" />
                      </button>
                    )}
                  </>
                )}
              />
            )}

            {/* Staged */}
            {status.staged.length > 0 && (
              <ChangeSection
                title={`Staged (${status.staged.length})`}
                files={status.staged}
                headerActions={
                  <button
                    type="button"
                    disabled={Boolean(busyAction)}
                    onClick={() =>
                      void runAction("Unstaging all…", async () => {
                        setStatus(await api.gitUnstage(sessionId, { repo: repoArg, all: true }));
                      })
                    }
                    title="Unstage everything"
                    className="rounded px-1.5 py-0.5 text-[10px] text-fg-subtle hover:bg-fg/10 hover:text-fg"
                  >
                    Unstage all
                  </button>
                }
                onClickFile={(f) =>
                  void openDiff({
                    title: f.path,
                    subtitle: "Staged change",
                    path: f.path,
                    staged: true,
                    fromWorkingTree: true,
                  })
                }
                renderActions={(f) => (
                  <>
                    <button
                      type="button"
                      title="Unstage"
                      onClick={() =>
                        void runAction("Unstaging…", async () => {
                          setStatus(await api.gitUnstage(sessionId, { repo: repoArg, paths: [f.path] }));
                        })
                      }
                      className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                    >
                      <LuMinus className="h-3 w-3" />
                    </button>
                    {onOpenFile && f.code !== "D" && (
                      <button
                        type="button"
                        title="Open in Files"
                        onClick={() => onOpenFile(workspacePathFor(f.path))}
                        className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                      >
                        <LuFolderOpen className="h-3 w-3" />
                      </button>
                    )}
                  </>
                )}
              />
            )}

            {/* Unstaged / Untracked */}
            {status.unstaged.length > 0 && (
              <ChangeSection
                title={`Changes (${status.unstaged.length})`}
                files={status.unstaged}
                headerActions={
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() =>
                        void runAction("Staging all…", async () => {
                          setStatus(await api.gitStage(sessionId, { repo: repoArg, all: true }));
                        })
                      }
                      title="Stage everything"
                      className="rounded px-1.5 py-0.5 text-[10px] text-fg-subtle hover:bg-fg/10 hover:text-fg"
                    >
                      Stage all
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() =>
                        void runAction("Stashing…", async () => {
                          const r = await api.gitStash(sessionId, { repo: repoArg, action: "push" });
                          setStatus(r.status);
                          setNotice({ tone: "info", text: r.output || "Stashed changes." });
                        })
                      }
                      title="Stash everything"
                      className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                    >
                      <LuArchive className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() =>
                        setConfirmDiscard({
                          label: `all ${status.unstaged.length} unstaged change(s)`,
                          all: true,
                        })
                      }
                      title="Discard all unstaged changes"
                      className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                    >
                      <LuRotateCcw className="h-3 w-3" />
                    </button>
                  </div>
                }
                onClickFile={(f) =>
                  void openDiff({
                    title: f.path,
                    subtitle: f.untracked ? "Untracked file" : "Unstaged change",
                    path: f.path,
                    staged: false,
                    fromWorkingTree: true,
                  })
                }
                renderActions={(f) => (
                  <>
                    <button
                      type="button"
                      title="Stage"
                      onClick={() =>
                        void runAction("Staging…", async () => {
                          setStatus(await api.gitStage(sessionId, { repo: repoArg, paths: [f.path] }));
                        })
                      }
                      className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                    >
                      <LuPlus className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      title={f.untracked ? `Delete ${f.path}` : `Discard changes to ${f.path}`}
                      onClick={() => setConfirmDiscard({ label: f.path, paths: [f.path] })}
                      className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                    >
                      <LuRotateCcw className="h-3 w-3" />
                    </button>
                    {onOpenFile && f.code !== "D" && (
                      <button
                        type="button"
                        title="Open in Files"
                        onClick={() => onOpenFile(workspacePathFor(f.path))}
                        className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                      >
                        <LuFolderOpen className="h-3 w-3" />
                      </button>
                    )}
                  </>
                )}
              />
            )}

            {/* Stashes */}
            {status.stashes.length > 0 && (
              <div className="border-t border-line pt-2">
                <button
                  type="button"
                  onClick={() => setStashesOpen((v) => !v)}
                  className="flex w-full items-center gap-1.5 text-[11px] font-medium text-fg-subtle hover:text-fg"
                >
                  {stashesOpen ? (
                    <LuChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <LuChevronRight className="h-3.5 w-3.5" />
                  )}
                  Stashes ({status.stashes.length})
                </button>
                {stashesOpen && (
                  <ul className="mt-1.5 space-y-1">
                    {status.stashes.map((s) => (
                      <li
                        key={s.ref}
                        className="flex items-center gap-1.5 rounded-lg border border-line/70 bg-surface/50 px-2 py-1.5 text-xs"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            void openDiff({
                              title: s.ref,
                              subtitle: s.message,
                              stash: s.ref,
                            })
                          }
                          className="min-w-0 flex-1 truncate text-left text-fg hover:text-accent"
                        >
                          <span className="font-mono text-[10px] text-fg-faint">{s.ref} </span>
                          {s.message}
                        </button>
                        <button
                          type="button"
                          disabled={Boolean(busyAction)}
                          onClick={() =>
                            void runAction("Applying stash…", async () => {
                              const r = await api.gitStash(sessionId, { repo: repoArg, action: "apply", ref: s.ref });
                              setStatus(r.status);
                            })
                          }
                          className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:bg-fg/10"
                        >
                          Apply
                        </button>
                        <button
                          type="button"
                          disabled={Boolean(busyAction)}
                          onClick={() =>
                            void runAction("Popping stash…", async () => {
                              const r = await api.gitStash(sessionId, { repo: repoArg, action: "pop", ref: s.ref });
                              setStatus(r.status);
                            })
                          }
                          className="rounded border border-line px-1.5 py-0.5 text-[10px] text-fg-muted hover:bg-fg/10"
                        >
                          Pop
                        </button>
                        <button
                          type="button"
                          disabled={Boolean(busyAction)}
                          onClick={() => setConfirmDropStash(s.ref)}
                          title="Drop stash"
                          className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                        >
                          <LuTrash2 className="h-3 w-3" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </div>
      ) : tab === "history" ? (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-2.5">
          {selectedCommit ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setSelectedCommit(null)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-fg-muted hover:bg-fg/10 hover:text-fg"
                >
                  <LuArrowLeft className="h-3.5 w-3.5" />
                  History
                </button>
                <span className="font-mono text-xs text-accent">{selectedCommit.short}</span>
                <button
                  type="button"
                  onClick={() => void navigator.clipboard?.writeText(selectedCommit.hash)}
                  title="Copy full commit hash"
                  className="rounded p-1 text-fg-faint hover:bg-fg/10 hover:text-fg"
                >
                  <LuCopy className="h-3 w-3" />
                </button>
              </div>
              <div className="rounded-xl border border-line bg-surface/60 p-3">
                <h4 className="text-xs font-semibold text-fg">{selectedCommit.subject}</h4>
                {selectedCommit.body && (
                  <pre className="mt-2 whitespace-pre-wrap font-sans text-xs text-fg-muted">
                    {selectedCommit.body}
                  </pre>
                )}
                <p className="mt-2 text-[11px] text-fg-faint">
                  {selectedCommit.author} · {shortDate(selectedCommit.date)}
                </p>
              </div>
              <ChangeSection
                title={`Changed files (${selectedCommit.files.length})`}
                files={selectedCommit.files}
                onClickFile={(f) =>
                  void openDiff({
                    title: f.path,
                    subtitle: `${selectedCommit.short}: ${selectedCommit.subject}`,
                    path: f.path,
                    commit: selectedCommit.hash,
                  })
                }
              />
            </div>
          ) : (
            <div className="space-y-2.5">
              {/* Compare with base */}
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => (compareOpen ? setCompareOpen(false) : void openCompare())}
                  className="inline-flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-[11px] text-fg-muted hover:bg-fg/5 hover:text-fg"
                >
                  <LuHistory className="h-3.5 w-3.5" />
                  {compareOpen ? "Hide branch compare" : "Compare branch with base"}
                </button>
                {compareOpen && (
                  <div className="flex items-center gap-1">
                    <input
                      value={compareBase}
                      onChange={(e) => setCompareBase(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && void openCompare(compareBase)}
                      placeholder="main"
                      className="w-24 rounded-md border border-line bg-canvas px-2 py-0.5 text-[11px] text-fg outline-none focus:border-accent"
                    />
                    <button
                      type="button"
                      onClick={() => void openCompare(compareBase)}
                      className="rounded-md bg-fg/10 px-2 py-0.5 text-[11px] text-fg hover:bg-fg/15"
                    >
                      Go
                    </button>
                  </div>
                )}
              </div>

              {compareOpen && (
                <div className="space-y-2 rounded-xl border border-line bg-surface/50 p-2.5">
                  {compareError ? (
                    <p className="text-xs text-danger">{compareError}</p>
                  ) : compareData ? (
                    <>
                      <p className="text-[11px] text-fg-subtle">
                        Comparing <span className="font-mono text-fg">{status.branch}</span> vs{" "}
                        <span className="font-mono text-fg">{compareData.base}</span>:{" "}
                        {compareData.commits.length} commit(s), {compareData.files.length} file(s)
                      </p>
                      {compareData.files.length > 0 && (
                        <ChangeSection
                          title="Diff vs base"
                          files={compareData.files}
                          onClickFile={(f) =>
                            void openDiff({
                              title: f.path,
                              subtitle: `${compareData.base}...HEAD`,
                              path: f.path,
                              base: compareData.base,
                            })
                          }
                        />
                      )}
                    </>
                  ) : (
                    <p className="text-xs text-fg-faint">Comparing…</p>
                  )}
                </div>
              )}

              {/* Commits list */}
              {commits.length === 0 && !loadingHistory ? (
                <p className="py-6 text-center text-xs text-fg-faint">No commits yet.</p>
              ) : (
                <ul className="space-y-1">
                  {commits.map((c) => (
                    <li key={c.hash}>
                      <button
                        type="button"
                        onClick={() =>
                          api
                            .gitCommitDetail(sessionId, c.hash, repoArg)
                            .then(setSelectedCommit)
                            .catch((e) => setNotice({ tone: "error", text: String(e) }))
                        }
                        className="flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left transition hover:bg-fg/5"
                      >
                        <LuGitCommitHorizontal className="mt-0.5 h-3.5 w-3.5 shrink-0 text-fg-faint" />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-xs font-medium text-fg">{c.subject}</span>
                            {c.isMerge && (
                              <span className="shrink-0 rounded bg-fg/10 px-1 py-0.2 text-[9px] text-fg-faint">
                                merge
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-2 text-[10px] text-fg-faint">
                            <span className="font-mono">{c.short}</span>
                            <span className="truncate">{c.author}</span>
                            <span className="ml-auto shrink-0">{shortDate(c.date)}</span>
                          </div>
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              )}

              {hasMoreCommits && (
                <div className="pt-2 text-center">
                  <button
                    type="button"
                    disabled={loadingHistory}
                    onClick={() => void loadHistory(commits.length)}
                    className="rounded-lg border border-line px-3 py-1 text-xs text-fg-muted hover:bg-fg/5 hover:text-fg disabled:opacity-40"
                  >
                    {loadingHistory ? "Loading…" : "Older commits…"}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      ) : tab === "branches" ? (
        <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto p-2.5">
          {/* New branch */}
          <div className="flex gap-1.5">
            <input
              value={newBranchName}
              onChange={(e) => setNewBranchName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && newBranchName.trim()) {
                  void runAction(`Creating ${newBranchName.trim()}…`, async () => {
                    const r = await api.gitBranchAction(sessionId, {
                      repo: repoArg,
                      action: "create",
                      name: newBranchName.trim(),
                    });
                    setBranches(r.branches);
                    setStatus(r.status);
                    setNewBranchName("");
                  });
                }
              }}
              placeholder="New branch name…"
              className="min-w-0 flex-1 rounded-lg border border-line bg-canvas px-2.5 py-1 text-xs text-fg outline-none focus:border-accent"
            />
            <button
              type="button"
              disabled={Boolean(busyAction) || !newBranchName.trim()}
              onClick={() =>
                void runAction(`Creating ${newBranchName.trim()}…`, async () => {
                  const r = await api.gitBranchAction(sessionId, {
                    repo: repoArg,
                    action: "create",
                    name: newBranchName.trim(),
                  });
                  setBranches(r.branches);
                  setStatus(r.status);
                  setNewBranchName("");
                })
              }
              className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas disabled:opacity-40"
            >
              Create
            </button>
          </div>

          <input
            value={branchFilter}
            onChange={(e) => setBranchFilter(e.target.value)}
            placeholder="Filter branches…"
            className="rounded-lg border border-line bg-canvas px-2.5 py-1 text-xs text-fg outline-none focus:border-accent"
          />

          {/* Local branches */}
          <div>
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-fg-faint">
              Local
            </div>
            <ul className="space-y-0.5">
              {(branches?.local ?? [])
                .filter((b) => !branchFilter.trim() || b.name.toLowerCase().includes(branchFilter.toLowerCase()))
                .map((b) => (
                  <li
                    key={b.name}
                    className="group flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs hover:bg-fg/5"
                  >
                    <button
                      type="button"
                      disabled={b.current || Boolean(busyAction)}
                      onClick={() =>
                        void runAction(`Switching to ${b.name}…`, async () => {
                          const r = await api.gitBranchAction(sessionId, {
                            repo: repoArg,
                            action: "checkout",
                            name: b.name,
                          });
                          setBranches(r.branches);
                          setStatus(r.status);
                        })
                      }
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    >
                      <span className="w-3.5 shrink-0 text-accent">
                        {b.current ? <LuCheck className="h-3.5 w-3.5" /> : null}
                      </span>
                      <span className={`truncate font-mono text-[11px] ${b.current ? "font-semibold text-fg" : "text-fg-muted hover:text-fg"}`}>
                        {b.name}
                      </span>
                      {b.gone && (
                        <span className="rounded bg-warn/15 px-1 text-[9px] text-warn">gone</span>
                      )}
                    </button>
                    <span className="font-mono text-[10px] text-fg-faint">{b.short}</span>
                    {!b.current && (
                      <button
                        type="button"
                        disabled={Boolean(busyAction)}
                        onClick={() => setConfirmDeleteBranch({ name: b.name, force: false })}
                        title={`Delete ${b.name}`}
                        className="rounded p-1 text-fg-faint opacity-0 transition hover:bg-danger/10 hover:text-danger group-hover:opacity-100"
                      >
                        <LuTrash2 className="h-3 w-3" />
                      </button>
                    )}
                  </li>
                ))}
            </ul>
          </div>

          {/* Remote branches */}
          {(branches?.remote.length ?? 0) > 0 && (
            <div>
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-fg-faint">
                On the remote
              </div>
              <ul className="space-y-0.5">
                {(branches?.remote ?? [])
                  .filter((b) => !branchFilter.trim() || b.name.toLowerCase().includes(branchFilter.toLowerCase()))
                  .map((b) => (
                    <li key={b.name} className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs hover:bg-fg/5">
                      <button
                        type="button"
                        disabled={Boolean(busyAction)}
                        onClick={() =>
                          void runAction(`Checking out ${b.name}…`, async () => {
                            const r = await api.gitBranchAction(sessionId, {
                              repo: repoArg,
                              action: "checkout",
                              name: b.name,
                              remote: true,
                            });
                            setBranches(r.branches);
                            setStatus(r.status);
                          })
                        }
                        className="min-w-0 flex-1 truncate text-left font-mono text-[11px] text-fg-subtle hover:text-fg"
                      >
                        {b.name}
                      </button>
                      <span className="font-mono text-[10px] text-fg-faint">{b.short}</span>
                    </li>
                  ))}
              </ul>
            </div>
          )}
        </div>
      ) : (
        /* Pull Requests Tab */
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-2.5">
          {loadingPrs && !prList ? (
            <div className="py-8 text-center text-xs text-fg-faint">Loading pull requests…</div>
          ) : prList && !prList.available ? (
            <div className="space-y-2 rounded-xl border border-line bg-surface/60 p-4 text-xs text-fg-muted">
              <div className="flex items-center gap-2 font-medium text-fg">
                <LuGitPullRequest className="h-4 w-4 text-fg-faint" />
                Pull requests unavailable
              </div>
              <p className="text-fg-subtle">{prList.reason}</p>
            </div>
          ) : selectedPr ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setSelectedPr(null)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-fg-muted hover:bg-fg/10 hover:text-fg"
                >
                  <LuArrowLeft className="h-3.5 w-3.5" />
                  PRs
                </button>
                <span className="font-mono text-xs text-accent">#{selectedPr.number}</span>
                <a
                  href={selectedPr.url}
                  target="_blank"
                  rel="noreferrer"
                  className="ml-auto inline-flex items-center gap-1 text-[11px] text-accent hover:underline"
                >
                  GitHub <LuExternalLink className="h-3 w-3" />
                </a>
              </div>

              <div className="rounded-xl border border-line bg-surface/60 p-3">
                <h4 className="text-xs font-semibold text-fg">{selectedPr.title}</h4>
                <p className="mt-1 font-mono text-[10px] text-fg-faint">
                  {selectedPr.headRefName} → {selectedPr.baseRefName} · {selectedPr.state}
                  {selectedPr.isDraft ? " (Draft)" : ""}
                </p>
                {selectedPr.body && (
                  <pre className="mt-2 whitespace-pre-wrap font-sans text-xs text-fg-muted">
                    {selectedPr.body}
                  </pre>
                )}
              </div>

              {/* Actions: Checkout & Merge */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={Boolean(busyAction)}
                  onClick={() =>
                    void runAction(`Checking out PR #${selectedPr.number}…`, async () => {
                      const r = await api.gitPrAction(sessionId, selectedPr.number, {
                        repo: repoArg,
                        action: "checkout",
                      });
                      setStatus(r.status);
                      setNotice({ tone: "info", text: `Checked out PR #${selectedPr.number}.` });
                    })
                  }
                  className="rounded-lg border border-line px-2.5 py-1 text-xs text-fg-muted hover:bg-fg/5 hover:text-fg"
                >
                  Check out branch
                </button>
                {selectedPr.state === "OPEN" && !selectedPr.isDraft && (
                  <div className="ml-auto flex items-center gap-1.5">
                    <select
                      value={mergeMethod}
                      onChange={(e) => setMergeMethod(e.target.value as "squash" | "merge" | "rebase")}
                      className="rounded-md border border-line bg-canvas px-1.5 py-1 text-[11px] text-fg"
                    >
                      <option value="squash">Squash</option>
                      <option value="merge">Merge</option>
                      <option value="rebase">Rebase</option>
                    </select>
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() => setConfirmMergePr(selectedPr.number)}
                      className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas hover:opacity-90"
                    >
                      <LuGitMerge className="h-3.5 w-3.5" />
                      Merge
                    </button>
                  </div>
                )}
              </div>

              {/* Comment / Review */}
              <div className="space-y-1.5 rounded-xl border border-line bg-surface/40 p-2.5">
                <textarea
                  rows={2}
                  value={prCommentText}
                  onChange={(e) => setPrCommentText(e.target.value)}
                  placeholder="Write a comment or review…"
                  className="w-full resize-none rounded-lg border border-line bg-canvas px-2 py-1.5 text-xs text-fg outline-none focus:border-accent"
                />
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    disabled={Boolean(busyAction) || !prCommentText.trim()}
                    onClick={() =>
                      void runAction("Commenting…", async () => {
                        await api.gitPrAction(sessionId, selectedPr.number, {
                          repo: repoArg,
                          action: "comment",
                          body: prCommentText,
                        });
                        setPrCommentText("");
                        const refreshed = await api.gitPrDetail(sessionId, selectedPr.number, repoArg);
                        setSelectedPr(refreshed.pr);
                      })
                    }
                    className="rounded-md border border-line px-2 py-1 text-[11px] text-fg hover:bg-fg/10 disabled:opacity-40"
                  >
                    Comment
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busyAction)}
                    onClick={() =>
                      void runAction("Approving…", async () => {
                        await api.gitPrAction(sessionId, selectedPr.number, {
                          repo: repoArg,
                          action: "approve",
                          body: prCommentText,
                        });
                        setPrCommentText("");
                        const refreshed = await api.gitPrDetail(sessionId, selectedPr.number, repoArg);
                        setSelectedPr(refreshed.pr);
                      })
                    }
                    className="rounded-md bg-emerald-500/15 px-2 py-1 text-[11px] text-emerald-500 hover:bg-emerald-500/25"
                  >
                    Approve
                  </button>
                </div>
              </div>

              {/* Changed files in PR */}
              {selectedPr.files && selectedPr.files.length > 0 && (
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-fg-faint">
                    Files ({selectedPr.files.length})
                  </div>
                  <ul className="space-y-0.5 text-xs">
                    {selectedPr.files.map((f) => (
                      <li key={f.path} className="flex items-center gap-2 rounded px-2 py-1 font-mono text-[11px]">
                        <span className="min-w-0 flex-1 truncate text-fg-muted">{f.path}</span>
                        <span className="text-emerald-500">+{f.additions}</span>
                        <span className="text-danger">-{f.deletions}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {/* Current branch PR or Create PR CTA */}
              {prList?.currentPr ? (
                <button
                  type="button"
                  onClick={() =>
                    api
                      .gitPrDetail(sessionId, prList.currentPr!.number, repoArg)
                      .then((r) => setSelectedPr(r.pr))
                      .catch((e) => setNotice({ tone: "error", text: String(e) }))
                  }
                  className="flex w-full items-center gap-2 rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-left text-xs"
                >
                  <LuGitPullRequest className="h-4 w-4 shrink-0 text-accent" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-fg">
                      This branch: #{prList.currentPr.number} {prList.currentPr.title}
                    </div>
                    <div className="text-[10px] text-fg-subtle">{prList.currentPr.state}</div>
                  </div>
                </button>
              ) : status.branch && !["main", "master"].includes(status.branch) && !status.detached ? (
                createPrOpen ? (
                  <div className="space-y-2 rounded-xl border border-line bg-surface/60 p-3">
                    <input
                      value={prTitle}
                      onChange={(e) => setPrTitle(e.target.value)}
                      placeholder="Pull request title…"
                      className="w-full rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
                    />
                    <textarea
                      rows={3}
                      value={prBody}
                      onChange={(e) => setPrBody(e.target.value)}
                      placeholder="Description (Markdown)…"
                      className="w-full resize-none rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent"
                    />
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <input
                        value={prBase}
                        onChange={(e) => setPrBase(e.target.value)}
                        placeholder="Base (main)"
                        className="w-28 rounded-lg border border-line bg-canvas px-2 py-1 text-xs text-fg outline-none focus:border-accent"
                      />
                      <label className="inline-flex items-center gap-1 text-[11px] text-fg-muted">
                        <input
                          type="checkbox"
                          checked={prDraft}
                          onChange={(e) => setPrDraft(e.target.checked)}
                          className="accent-accent"
                        />
                        Draft
                      </label>
                      <div className="ml-auto flex gap-1.5">
                        <button
                          type="button"
                          onClick={() => setCreatePrOpen(false)}
                          className="rounded-lg px-2 py-1 text-xs text-fg-subtle hover:bg-fg/10"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={Boolean(busyAction) || !prTitle.trim()}
                          onClick={() =>
                            void runAction("Creating PR…", async () => {
                              const res = await api.gitCreatePr(sessionId, {
                                repo: repoArg,
                                title: prTitle,
                                body: prBody,
                                base: prBase || undefined,
                                draft: prDraft,
                              });
                              setCreatePrOpen(false);
                              setPrTitle("");
                              setPrBody("");
                              setNotice({ tone: "info", text: `Opened PR: ${res.url}` });
                              await loadPrs(prState);
                            })
                          }
                          className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-canvas disabled:opacity-40"
                        >
                          {status.upstream ? "Open PR" : "Push & Open"}
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => void openCreatePrForm()}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-accent/40 bg-accent/5 px-3 py-2 text-xs text-accent hover:bg-accent/10"
                  >
                    <LuGitPullRequest className="h-3.5 w-3.5" />
                    Open pull request for {status.branch}
                  </button>
                )
              ) : null}

              {/* Filter pills */}
              <div className="flex items-center gap-1 text-[11px]">
                {(["open", "merged", "closed", "all"] as const).map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => setPrState(s)}
                    className={`rounded-md px-2 py-0.5 capitalize transition ${
                      prState === s
                        ? "bg-accent/15 font-medium text-accent"
                        : "text-fg-subtle hover:bg-fg/5 hover:text-fg"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>

              {/* PR list */}
              {prList && prList.prs.length === 0 ? (
                <p className="py-6 text-center text-xs text-fg-faint">No {prState} pull requests.</p>
              ) : (
                <ul className="space-y-1">
                  {(prList?.prs ?? []).map((pr) => (
                    <li key={pr.number}>
                      <button
                        type="button"
                        onClick={() =>
                          api
                            .gitPrDetail(sessionId, pr.number, repoArg)
                            .then((r) => setSelectedPr(r.pr))
                            .catch((e) => setNotice({ tone: "error", text: String(e) }))
                        }
                        className="flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left transition hover:bg-fg/5"
                      >
                        <LuGitPullRequest className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-xs font-medium text-fg">
                            #{pr.number} {pr.title}
                          </div>
                          <div className="text-[10px] text-fg-faint">
                            {pr.headRefName} → {pr.baseRefName}
                            {pr.author?.login ? ` · @${pr.author.login}` : ""}
                          </div>
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {/* Confirmation dialogs */}
      {confirmDiscard && (
        <ConfirmDialog
          title={`Discard ${confirmDiscard.label}?`}
          message="Unstaged edits will be reverted and untracked files permanently deleted. This cannot be undone."
          confirmLabel="Discard"
          onConfirm={() => {
            const payload = confirmDiscard;
            setConfirmDiscard(null);
            void runAction("Discarding…", async () => {
              const st = await api.gitDiscard(sessionId, {
                repo: repoArg,
                paths: payload.paths,
                all: payload.all,
              });
              setStatus(st);
              setDiffView(null);
            });
          }}
          onCancel={() => setConfirmDiscard(null)}
        />
      )}

      {confirmDropStash && (
        <ConfirmDialog
          title={`Drop ${confirmDropStash}?`}
          message="This permanently discards the stashed changes."
          confirmLabel="Drop stash"
          onConfirm={() => {
            const ref = confirmDropStash;
            setConfirmDropStash(null);
            void runAction("Dropping stash…", async () => {
              const r = await api.gitStash(sessionId, { repo: repoArg, action: "drop", ref });
              setStatus(r.status);
            });
          }}
          onCancel={() => setConfirmDropStash(null)}
        />
      )}

      {confirmDeleteBranch && (
        <ConfirmDialog
          title={
            confirmDeleteBranch.force
              ? `Force-delete unmerged branch "${confirmDeleteBranch.name}"?`
              : `Delete local branch "${confirmDeleteBranch.name}"?`
          }
          message={
            confirmDeleteBranch.force
              ? `${confirmDeleteBranch.reason ?? "This branch has commits not merged into HEAD."} Deleting it anyway will lose unreferenced commits.`
              : "This deletes the local branch (not on the remote)."
          }
          confirmLabel={confirmDeleteBranch.force ? "Delete anyway" : "Delete branch"}
          onConfirm={() =>
            void handleDeleteBranch(confirmDeleteBranch.name, confirmDeleteBranch.force)
          }
          onCancel={() => setConfirmDeleteBranch(null)}
        />
      )}

      {confirmMergePr !== null && (
        <ConfirmDialog
          title={`Merge PR #${confirmMergePr} (${mergeMethod})?`}
          message={
            deleteAfterMerge
              ? `This will ${mergeMethod}-merge PR #${confirmMergePr} and delete its head branch.`
              : `This will ${mergeMethod}-merge PR #${confirmMergePr}.`
          }
          confirmLabel="Merge PR"
          onConfirm={() => {
            const num = confirmMergePr;
            setConfirmMergePr(null);
            void runAction(`Merging PR #${num}…`, async () => {
              const r = await api.gitPrAction(sessionId, num, {
                repo: repoArg,
                action: "merge",
                method: mergeMethod,
                deleteBranch: deleteAfterMerge,
              });
              setStatus(r.status);
              setSelectedPr(null);
              setNotice({ tone: "info", text: `Merged PR #${num}.` });
              await loadPrs(prState);
            });
          }}
          onCancel={() => {
            setConfirmMergePr(null);
            setDeleteAfterMerge(true);
          }}
        />
      )}
    </div>
  );
}

function ChangeSection({
  title,
  tone = "text-fg-faint",
  files,
  headerActions,
  onClickFile,
  renderActions,
}: {
  title: string;
  tone?: string;
  files: GitChangedFile[];
  headerActions?: React.ReactNode;
  onClickFile: (file: GitChangedFile) => void;
  renderActions?: (file: GitChangedFile) => React.ReactNode;
}) {
  return (
    <div>
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className={`text-[10px] font-semibold uppercase tracking-wider ${tone}`}>
          {title}
        </span>
        {headerActions}
      </div>
      <ul className="space-y-0.5">
        {files.map((f) => (
          <li
            key={`${f.code}:${f.path}`}
            className="group flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs transition hover:bg-fg/5"
          >
            <span
              className={`w-3.5 shrink-0 text-center font-mono text-[10px] font-bold ${
                CODE_TONE[f.code] ?? "text-fg-subtle"
              }`}
            >
              {f.code}
            </span>
            <button
              type="button"
              onClick={() => onClickFile(f)}
              className="min-w-0 flex-1 truncate text-left font-mono text-[11px] text-fg hover:text-accent"
              title={f.origPath ? `${f.origPath} → ${f.path}` : f.path}
            >
              {f.path}
              {f.origPath && (
                <span className="ml-1 text-[10px] text-fg-faint">← {f.origPath}</span>
              )}
            </button>
            {renderActions && (
              <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
                {renderActions(f)}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
