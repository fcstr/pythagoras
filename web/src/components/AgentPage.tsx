import { useCallback, useEffect, useMemo, useState } from "react";
import {
  LuBot,
  LuCheck,
  LuFileText,
  LuFolder,
  LuHeartPulse,
  LuMessageSquare,
  LuMonitor,
  LuPencil,
  LuPlus,
  LuRadio,
  LuRefreshCw,
  LuTrash2,
} from "react-icons/lu";
import {
  api,
  type Agent,
  type AgentSession,
  type AgentSetup as Setup,
  type SessionStatus,
} from "../api";
import { when } from "../time";
import { AgentHeartbeat } from "./AgentHeartbeat";
import { AgentSetup } from "./AgentSetup";
import { Modal } from "./Modal";

const STATUS_STYLE: Record<SessionStatus, string> = {
  running: "bg-accent animate-pulse",
  idle: "bg-fg-faint",
  error: "bg-danger",
  interrupted: "bg-warn",
};

const BROWSER = "browser";
const WORKSPACE = "__workspace__";
type AgentTab = "conversations" | "files" | "heartbeat";

export function AgentPage({
  onSelect,
  onAgentsChanged,
}: {
  onSelect: (id: string) => void;
  onAgentsChanged?: () => void;
}) {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [selectedId, setSelectedId] = useState<string>("home");
  const [tab, setTab] = useState<AgentTab>("conversations");

  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [home, setHome] = useState("");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState("");
  const [deleting, setDeleting] = useState<Agent | null>(null);

  const loadAgents = useCallback(async () => {
    try {
      const r = await api.agents();
      setAgents(r.agents);
      setSelectedId((prev) =>
        r.agents.some((a) => a.id === prev) ? prev : (r.agents[0]?.id ?? "home"),
      );
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const loadSelected = useCallback(
    (id: string) => {
      api
        .agentSessions(id)
        .then((r) => {
          setSessions(r.sessions);
          setHome(r.agentHome);
        })
        .catch(() => {})
        .finally(() => setLoading(false));
    },
    [],
  );

  useEffect(() => {
    void loadAgents();
    const t = setInterval(() => void loadAgents(), 10_000);
    return () => clearInterval(t);
  }, [loadAgents]);

  useEffect(() => {
    setLoading(true);
    setRenaming(false);
    api
      .agentSetup(selectedId)
      .then(setSetup)
      .catch(() => setSetup(null));
    loadSelected(selectedId);
    const t = setInterval(() => loadSelected(selectedId), 5000);
    return () => clearInterval(t);
  }, [selectedId, loadSelected]);

  const selected = useMemo(
    () => agents.find((a) => a.id === selectedId) ?? agents[0] ?? null,
    [agents, selectedId],
  );

  const groups = useMemo(() => {
    const out = new Map<
      string,
      { name: string; kind: string | null; present: boolean; items: AgentSession[] }
    >();
    for (const s of sessions) {
      const isTask = s.kind === "task" && !s.channel;
      const key = isTask ? WORKSPACE : (s.channel?.slug ?? "none");
      if (!out.has(key)) {
        out.set(key, {
          name: isTask
            ? "Workspace & home chats"
            : key === BROWSER
              ? "Here, in the portal"
              : (s.channel?.name ?? "No channel"),
          kind: isTask ? null : (s.channel?.kind ?? null),
          present: isTask || key === BROWSER ? true : (s.channel?.present ?? false),
          items: [],
        });
      }
      out.get(key)!.items.push(s);
    }
    return [...out.entries()];
  }, [sessions]);

  const commitRename = async () => {
    if (!selected) return;
    const trimmed = renameDraft.trim();
    setRenaming(false);
    if (!trimmed || trimmed === selected.name) return;
    setError(null);
    try {
      const updated = await api.renameAgent(selected.id, trimmed);
      setAgents((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
      onAgentsChanged?.();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const updateAgentInState = (updated: Agent) => {
    setAgents((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
    onAgentsChanged?.();
  };

  // First-run setup wizard when the selected (or only) agent is not initialised yet and user is on Files or single-agent default.
  const showWizardOnly = agents.length <= 1 && setup && !setup.initialised;
  if (showWizardOnly) {
    return (
      <div className="flex h-full flex-col overflow-y-auto">
        <AgentSetup
          home={setup.home}
          agentId={selected?.id}
          initialName={selected && selected.name !== "Home" ? selected.name : ""}
          onDone={(next) => {
            setSetup(next);
            void loadAgents();
            onAgentsChanged?.();
          }}
        />
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto w-full max-w-3xl">
          {/* Multi-agent switcher bar */}
          <div className="mb-4 flex flex-wrap items-center gap-1.5">
            {agents.map((a) => {
              const isSelected = a.id === selected?.id;
              return (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => setSelectedId(a.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm transition ${
                    isSelected
                      ? "bg-accent/15 font-medium text-accent ring-1 ring-inset ring-accent/30"
                      : "bg-raised/60 text-fg-muted hover:bg-fg/5 hover:text-fg"
                  }`}
                >
                  <LuBot className="h-3.5 w-3.5 shrink-0" />
                  <span className="max-w-[10rem] truncate">{a.name}</span>
                  {a.heartbeat.running && (
                    <span className="h-2 w-2 rounded-full bg-accent animate-pulse" title="Looking now" />
                  )}
                  {a.unreadNotes > 0 && (
                    <span className="rounded-full bg-accent px-1.5 py-0.2 text-[10px] font-semibold text-canvas">
                      {a.unreadNotes}
                    </span>
                  )}
                </button>
              );
            })}
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-dashed border-line px-2.5 py-1.5 text-xs text-fg-subtle transition hover:border-accent/50 hover:text-accent"
            >
              <LuPlus className="h-3.5 w-3.5" /> New agent
            </button>
          </div>

          {error && (
            <p className="mb-4 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>
          )}

          {selected && (
            <>
              <header className="rounded-2xl border border-line bg-gradient-to-br from-accent/10 via-transparent to-transparent px-5 py-5">
                <div className="flex items-start gap-3">
                  <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-accent/12 text-accent">
                    <LuBot className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      {renaming ? (
                        <input
                          autoFocus
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onBlur={() => void commitRename()}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void commitRename();
                            } else if (e.key === "Escape") {
                              setRenaming(false);
                            }
                          }}
                          className="rounded-md bg-raised px-2 py-0.5 text-base font-semibold text-fg outline-none ring-1 ring-accent/50"
                        />
                      ) : (
                        <h2 className="truncate text-base font-semibold text-fg">{selected.name}</h2>
                      )}
                      {selected.first && (
                        <span className="rounded bg-fg/5 px-1.5 py-0.5 text-[10px] text-fg-subtle">
                          default
                        </span>
                      )}
                      {!renaming && (
                        <button
                          type="button"
                          onClick={() => {
                            setRenameDraft(selected.name);
                            setRenaming(true);
                          }}
                          className="rounded p-1 text-fg-faint hover:bg-fg/5 hover:text-fg"
                          title="Rename agent"
                        >
                          <LuPencil className="h-3.5 w-3.5" />
                        </button>
                      )}
                      {!selected.first && (
                        <button
                          type="button"
                          onClick={() => setDeleting(selected)}
                          className="ml-auto rounded p-1.5 text-fg-subtle hover:bg-danger/10 hover:text-danger"
                          title="Delete agent"
                        >
                          <LuTrash2 className="h-4 w-4" />
                        </button>
                      )}
                    </div>
                    <p className="mt-0.5 max-w-xl text-sm text-fg-muted">
                      Own home directory, identity (<code>SOUL.md</code>), persistent memory (
                      <code>MEMORY.md</code>), and autonomous heartbeat.
                    </p>
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      setStarting(true);
                      setError(null);
                      try {
                        onSelect((await api.startAgentChat(undefined, selected.id)).id);
                      } catch (e) {
                        setError((e as Error).message);
                      } finally {
                        setStarting(false);
                      }
                    }}
                    disabled={starting}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-1.5 text-sm text-accent ring-1 ring-inset ring-accent/25 transition hover:bg-accent/20 disabled:opacity-40"
                  >
                    {starting ? (
                      <LuRefreshCw className="h-4 w-4 animate-spin" />
                    ) : (
                      <LuPlus className="h-4 w-4" />
                    )}
                    New conversation
                  </button>

                  <div className="flex items-baseline gap-1.5 rounded-lg bg-raised/60 px-2.5 py-1">
                    <span className="text-sm tabular-nums text-fg">{sessions.length}</span>
                    <span className="text-[11px] text-fg-subtle">conversations</span>
                  </div>
                  <div className="flex items-baseline gap-1.5 rounded-lg bg-raised/60 px-2.5 py-1">
                    <span className="text-sm tabular-nums text-accent">
                      {sessions.filter((s) => s.status === "running").length}
                    </span>
                    <span className="text-[11px] text-fg-subtle">running</span>
                  </div>
                  <div className="flex min-w-0 items-center gap-1.5 rounded-lg bg-raised/60 px-2.5 py-1">
                    <LuFolder className="h-3 w-3 shrink-0 text-fg-faint" />
                    <span className="truncate font-mono text-[11px] text-fg-subtle">
                      {home || selected.home}
                    </span>
                  </div>
                </div>
              </header>

              {/* Agent tabs */}
              <div className="mt-5 flex items-center gap-1 border-b border-line pb-2">
                {(
                  [
                    { id: "conversations", label: "Conversations", icon: <LuMessageSquare className="h-3.5 w-3.5" /> },
                    { id: "files", label: "Identity & Files", icon: <LuFileText className="h-3.5 w-3.5" /> },
                    {
                      id: "heartbeat",
                      label: "Heartbeat & Activity",
                      icon: <LuHeartPulse className="h-3.5 w-3.5" />,
                      badge: selected.unreadNotes,
                    },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                      tab === item.id
                        ? "bg-fg/[0.08] text-fg"
                        : "text-fg-muted hover:bg-fg/5 hover:text-fg"
                    }`}
                  >
                    {item.icon}
                    {item.label}
                    {"badge" in item && item.badge > 0 && (
                      <span className="rounded-full bg-accent px-1.5 text-[10px] font-semibold text-canvas">
                        {item.badge}
                      </span>
                    )}
                  </button>
                ))}
              </div>

              {tab === "heartbeat" ? (
                <AgentHeartbeat
                  agent={selected}
                  setup={setup}
                  onAgentUpdated={updateAgentInState}
                  onSetupUpdated={setSetup}
                  onOpenSession={onSelect}
                />
              ) : tab === "files" ? (
                setup && !setup.initialised ? (
                  <div className="mt-2">
                    <AgentSetup
                      home={setup.home}
                      agentId={selected.id}
                      initialName={selected.name !== "Home" ? selected.name : ""}
                      onDone={(next) => {
                        setSetup(next);
                        void loadAgents();
                        onAgentsChanged?.();
                      }}
                    />
                  </div>
                ) : setup ? (
                  <AgentFiles
                    agentId={selected.id}
                    setup={setup}
                    onSaved={(next) => {
                      setSetup(next);
                      void loadAgents();
                    }}
                  />
                ) : (
                  <p className="py-10 text-center text-sm text-fg-subtle">Loading files…</p>
                )
              ) : loading ? (
                <p className="py-12 text-center text-sm text-fg-subtle">Loading…</p>
              ) : sessions.length === 0 ? (
                <div className="mt-4 rounded-xl border border-dashed border-line px-4 py-10 text-center">
                  <p className="text-sm text-fg-muted">
                    No conversations for {selected.name} yet.
                  </p>
                  <p className="mx-auto mt-2 max-w-md text-xs text-fg-faint">
                    Start one above, assign a channel or routine to this agent, or pick{" "}
                    <strong>{selected.name}</strong> from the sidebar&apos;s New chat picker.
                  </p>
                </div>
              ) : (
                <div className="mt-5 space-y-5">
                  {groups.map(([id, group]) => (
                    <section key={id}>
                      <div className="flex items-center gap-2 px-1">
                        {id === BROWSER ? (
                          <LuMonitor className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                        ) : id === WORKSPACE ? (
                          <LuFolder className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                        ) : (
                          <LuRadio className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                        )}
                        <h3 className="truncate text-xs font-medium text-fg-muted">{group.name}</h3>
                        {group.kind && id !== BROWSER && id !== WORKSPACE && (
                          <span className="shrink-0 rounded bg-fg/5 px-1.5 py-0.5 text-[10px] text-fg-subtle">
                            {group.kind}
                          </span>
                        )}
                        {!group.present && (
                          <span
                            className="shrink-0 rounded bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn/90"
                            title={`Recreate a channel with the slug "${id}" to reconnect these`}
                          >
                            no channel
                          </span>
                        )}
                        <span className="ml-auto shrink-0 text-[11px] text-fg-faint">
                          {group.items.length}
                        </span>
                      </div>

                      <ul className="mt-1.5 space-y-1">
                        {group.items.map((s) => (
                          <li key={s.id}>
                            <button
                              type="button"
                              onClick={() => onSelect(s.id)}
                              className="flex w-full items-center gap-3 rounded-xl border border-line bg-raised/40 px-3 py-2.5 text-left transition hover:bg-fg/5"
                            >
                              <span
                                className={`h-2 w-2 shrink-0 rounded-full ${STATUS_STYLE[s.status]}`}
                              />
                              <div className="min-w-0 flex-1">
                                <p className="truncate text-sm text-fg">{s.title}</p>
                                <p className="truncate font-mono text-[10px] text-fg-faint">
                                  {s.channel_key || s.workspace}
                                </p>
                              </div>
                              <LuMessageSquare className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
                              <span className="shrink-0 text-[11px] text-fg-faint">
                                {when(s.updated_at)}
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    </section>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {creating && (
        <NewAgentModal
          onClose={() => setCreating(false)}
          onCreated={(created) => {
            setCreating(false);
            setAgents((prev) => [...prev, created]);
            setSelectedId(created.id);
            setTab("files");
            onAgentsChanged?.();
          }}
        />
      )}

      {deleting && (
        <DeleteAgentModal
          agent={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={async (deleteFolder) => {
            const id = deleting.id;
            await api.deleteAgent(id, deleteFolder);
            setDeleting(null);
            setSelectedId("home");
            await loadAgents();
            onAgentsChanged?.();
          }}
        />
      )}
    </div>
  );
}

function AgentFiles({
  agentId,
  setup,
  onSaved,
}: {
  agentId: string;
  setup: Setup;
  onSaved: (s: Setup) => void;
}) {
  const [open, setOpen] = useState<string>(setup.files[0]?.name ?? "SOUL.md");
  const [draft, setDraft] = useState(setup.files[0]?.content ?? "");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  const file = setup.files.find((f) => f.name === open) ?? setup.files[0];

  useEffect(() => {
    const f = setup.files.find((x) => x.name === open) ?? setup.files[0];
    if (f) {
      setOpen(f.name);
      setDraft(f.content);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentId, setup.home]);

  const save = async () => {
    if (!file) return;
    setBusy(true);
    try {
      onSaved(await api.saveAgentFile(file.name, draft, agentId));
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="mt-5">
      <div className="flex flex-wrap items-center gap-1.5">
        {setup.files.map((f) => (
          <button
            key={f.name}
            type="button"
            onClick={() => {
              setOpen(f.name);
              setDraft(f.content);
            }}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs transition ${
              file?.name === f.name
                ? "bg-accent/12 text-accent ring-1 ring-inset ring-accent/25"
                : "bg-fg/5 text-fg-muted hover:bg-fg/10"
            }`}
          >
            <LuFileText className="h-3.5 w-3.5" />
            {f.name}
          </button>
        ))}
        <span className="ml-auto text-[11px] text-fg-faint">
          loaded as context when a conversation starts
        </span>
      </div>

      {file && (
        <div className="mt-3">
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            rows={14}
            spellCheck={false}
            placeholder={
              file.name === "WATCH.md"
                ? "Things this agent should watch for during heartbeat runs."
                : ""
            }
            className="w-full resize-y rounded-lg border border-line bg-raised/60 px-3 py-2 font-mono text-xs leading-relaxed outline-none focus:border-accent/60"
          />
          <button
            type="button"
            onClick={() => void save()}
            disabled={busy || draft === file.content}
            className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-fg/5 px-3 py-2 text-sm text-fg transition hover:bg-fg/10 disabled:opacity-40"
          >
            {busy ? (
              <LuRefreshCw className="h-4 w-4 animate-spin" />
            ) : saved ? (
              <LuCheck className="h-4 w-4 text-ok" />
            ) : null}
            {saved ? "Saved" : "Save"}
          </button>
        </div>
      )}
    </section>
  );
}

function NewAgentModal({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (agent: Agent) => void;
}) {
  const [name, setName] = useState("");
  const [vibe, setVibe] = useState("");
  const [userName, setUserName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const setup = userName.trim()
        ? { agentName: name.trim(), vibe: vibe.trim(), userName: userName.trim() }
        : undefined;
      const created = await api.createAgent(name.trim(), setup);
      onCreated(created);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Modal
      title="New agent"
      subtitle="Creates an agent with its own home directory, identity, memory, and heartbeat"
      onClose={onClose}
      footer={
        <div className="flex items-center justify-end gap-2">
          {error && <p className="mr-auto text-xs text-danger">{error}</p>}
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-3 py-1.5 text-sm text-fg-muted hover:bg-fg/5"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={!name.trim() || busy}
            className="rounded-lg bg-accent/12 px-3 py-1.5 text-sm text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent/20 disabled:opacity-40"
          >
            {busy ? "Creating…" : "Create agent"}
          </button>
        </div>
      }
    >
      <div className="space-y-3">
        <label className="block text-xs text-fg-muted">
          Agent name
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void submit()}
            placeholder="e.g. Architect, Reviewer, Ops"
            className="mt-1 w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm outline-none placeholder:text-fg-faint focus:border-accent/60"
          />
        </label>
        <label className="block text-xs text-fg-muted">
          Role / character <span className="text-fg-faint">(optional)</span>
          <textarea
            value={vibe}
            onChange={(e) => setVibe(e.target.value)}
            rows={3}
            placeholder="Principal reviewer focused on correctness, security, and concise diffs."
            className="mt-1 w-full resize-y rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm outline-none placeholder:text-fg-faint focus:border-accent/60"
          />
        </label>
        <label className="block text-xs text-fg-muted">
          Who it works for <span className="text-fg-faint">(optional — fills PrimaryUser.md now)</span>
          <input
            value={userName}
            onChange={(e) => setUserName(e.target.value)}
            placeholder="Your name"
            className="mt-1 w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm outline-none placeholder:text-fg-faint focus:border-accent/60"
          />
        </label>
      </div>
    </Modal>
  );
}

function DeleteAgentModal({
  agent,
  onClose,
  onDeleted,
}: {
  agent: Agent;
  onClose: () => void;
  onDeleted: (deleteFolder: boolean) => Promise<void>;
}) {
  const [deleteFolder, setDeleteFolder] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await onDeleted(deleteFolder);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Delete agent "${agent.name}"?`}
      subtitle={agent.home}
      onClose={onClose}
      footer={
        <div className="flex items-center justify-end gap-2">
          {error && <p className="mr-auto text-xs text-danger">{error}</p>}
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-3 py-1.5 text-sm text-fg-muted hover:bg-fg/5"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void confirm()}
            disabled={busy}
            className="rounded-lg bg-danger/15 px-3 py-1.5 text-sm font-medium text-danger ring-1 ring-inset ring-danger/30 hover:bg-danger/25 disabled:opacity-40"
          >
            {busy ? "Deleting…" : "Delete agent"}
          </button>
        </div>
      }
    >
      <p className="text-sm text-fg-muted">
        Removes the agent and its {agent.chats} chat{agent.chats === 1 ? "" : "s"} and activity
        notes from the portal.
      </p>
      <label className="mt-4 flex cursor-pointer items-start gap-2.5 rounded-lg border border-line bg-raised/40 p-3 text-xs text-fg-muted">
        <input
          type="checkbox"
          checked={deleteFolder}
          onChange={(e) => setDeleteFolder(e.target.checked)}
          className="mt-0.5 accent-danger"
        />
        <span>
          Also delete its home directory (<code>SOUL.md</code>, <code>MEMORY.md</code>,{" "}
          <code>WATCH.md</code>). Leave unchecked to preserve its files on disk.
        </span>
      </label>
    </Modal>
  );
}
