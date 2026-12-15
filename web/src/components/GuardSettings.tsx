import { useEffect, useState, type ReactNode } from "react";
import { LuChevronDown, LuChevronRight, LuRefreshCw, LuShieldAlert } from "react-icons/lu";
import { api, type GuardState } from "../api";
import type { Tab } from "./ConfigModal";

const RULE_TEXT: Record<string, string> = {
  "pipe-to-shell": "Running something downloaded, or piped in, without anyone reading it first",
  "write-to-path": "Writing a file onto PATH, where it runs later without anyone asking for it",
  upload: "Sending data out of the box: HTTP body, scp/rsync, cloud bucket, mail, or raw socket",
  "read-credentials": "Reading where keys, tokens, and credentials are kept",
  publish: "Pushing to a git remote, which cannot be undone from here",
  persist: "Scheduling work, or changing what the agent loads as its own instructions, tools, or code",
  delegate: "Starting a subagent or a routine, which runs in a conversation of its own",
};

const ALWAYS: { title: string; why: string }[] = [
  {
    title: "Outside content is marked",
    why: "Mail, web fetches, package installs, untrusted MCP output, and browser pages reach the agent wrapped in a random-ID untrusted envelope that content cannot forge or close.",
  },
  {
    title: "A suspected injection is flagged",
    why: "Wording that tries to instruct the agent flags the result and taints the chat until you review and trust the result.",
  },
  {
    title: "Rules hold in chats, subagents, channels, and heartbeats",
    why: "Only scheduled routines can be exempted per rule. In browser chats you are asked per call; everywhere else risky calls are refused while tainted.",
  },
  {
    title: "Taint propagates from subagents to parents",
    why: "If a child subagent reads flagged content, its parent orchestrator chat is automatically tainted when the result returns.",
  },
  {
    title: "Secrets and agent instructions stay with the primary user",
    why: "Non-primary users and autonomous heartbeats cannot read keys/private notes or alter SOUL.md, AGENTS.md, skills, extensions, or routines.",
  },
  {
    title: "A tool switched off stays off every way",
    why: "Per-chat tool switches and chat modes are enforced on nested/scripted tool calls as well as direct calls.",
  },
];

const btnCls =
  "rounded-lg border border-line bg-raised/60 px-2.5 py-1 text-xs text-fg-muted transition hover:border-accent/40 hover:text-fg disabled:opacity-40";
const primaryCls =
  "rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";
const ghostCls =
  "rounded-lg px-2 py-1 text-xs text-fg-muted transition hover:bg-fg/10 hover:text-fg";

function Section({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="mb-6">
      <div className="mb-2.5">
        <h3 className="text-sm font-medium text-fg">{title}</h3>
        {hint && <p className="mt-0.5 text-xs text-fg-faint">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

function SwitchRow({
  title,
  detail,
  on,
  onChange,
}: {
  title: string;
  detail: string;
  on: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-xl border border-line bg-raised/40 px-3 py-2.5">
      <div className="min-w-0 flex-1">
        <span className="font-mono text-xs text-fg">{title}</span>
        <span className="mt-0.5 block text-xs text-fg-faint">{detail}</span>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={title}
        onClick={() => onChange(!on)}
        className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition ${
          on ? "bg-accent" : "bg-raised ring-1 ring-inset ring-line"
        }`}
      >
        <span
          className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
            on ? "left-[1.125rem]" : "left-0.5"
          }`}
        />
      </button>
    </div>
  );
}

function RoutineGroup({
  name,
  summary,
  children,
}: {
  name: string;
  summary: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="overflow-hidden rounded-xl border border-line bg-raised/30">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition hover:bg-fg/5"
      >
        {open ? (
          <LuChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
        ) : (
          <LuChevronRight className="h-3.5 w-3.5 shrink-0 text-fg-faint" />
        )}
        <span className="min-w-0 flex-1 truncate text-sm text-fg">{name}</span>
        <span className="shrink-0 text-xs text-fg-faint">{summary}</span>
      </button>
      {open && <div className="space-y-1.5 border-t border-line p-2.5">{children}</div>}
    </div>
  );
}

function StatusRow({
  label,
  value,
  warn,
  tab,
  onOpen,
}: {
  label: string;
  value: string;
  warn?: boolean;
  tab: Tab;
  onOpen: (tab: Tab) => void;
}) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-line bg-raised/40 px-3 py-2 text-sm">
      <span className="min-w-0 flex-1 basis-40 text-fg-muted">{label}</span>
      <span className={`min-w-0 ${warn ? "text-warn" : "text-fg"}`}>{value}</span>
      <button type="button" className={ghostCls} onClick={() => onOpen(tab)}>
        Open
      </button>
    </li>
  );
}

function formatExpiry(iso: string): string {
  try {
    const dt = new Date(iso.includes("T") ? iso : iso.replace(" ", "T") + "Z");
    return dt.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  } catch {
    return iso;
  }
}

export function GuardSettings({
  onError,
  onOpen,
}: {
  onError: (message: string) => void;
  onOpen: (tab: Tab) => void;
}) {
  const [state, setState] = useState<GuardState | null>(null);
  const [allowText, setAllowText] = useState("");
  const [allowSaved, setAllowSaved] = useState("");
  const [savingAllow, setSavingAllow] = useState(false);

  const load = async () => {
    try {
      const next = await api.guard();
      setState(next);
      setAllowText(next.allowlist);
      setAllowSaved(next.allowlist);
    } catch (e) {
      onError((e as Error).message);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  if (!state) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading guard settings…
      </p>
    );
  }

  const change = async (
    apply: (s: GuardState) => GuardState,
    undo: (s: GuardState) => GuardState,
    save: () => Promise<unknown>
  ) => {
    setState((s) => (s ? apply(s) : s));
    try {
      await save();
    } catch (e) {
      setState((s) => (s ? undo(s) : s));
      onError((e as Error).message);
      void load();
    }
  };

  const saveAllowlist = async () => {
    setSavingAllow(true);
    try {
      const { allowlist } = await api.setGuardAllowlist(allowText);
      setAllowText(allowlist);
      setAllowSaved(allowlist);
      setState((s) => (s ? { ...s, allowlist } : s));
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setSavingAllow(false);
    }
  };

  const sandboxLabel =
    state.sandbox === "on"
      ? "On"
      : state.sandbox === "off"
        ? "Off"
        : "Not available here";

  return (
    <div>
      <Section
        title="Guard"
        hint="Blast-radius limiter for prompt injection, untrusted content, and non-primary access."
      >
        {!state.running && (
          <div className="mb-3 flex items-start gap-2 rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
            <LuShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              The host guard extension is not active under the container executor. Container runs
              rely on Docker isolation instead.
            </span>
          </div>
        )}
        <ul className="space-y-1.5">
          <StatusRow
            label="OS Sandbox"
            value={sandboxLabel}
            warn={state.sandbox !== "on"}
            tab="sandbox"
            onOpen={onOpen}
          />
          <StatusRow
            label="Primary user"
            value={
              state.primary
                ? "Named"
                : "Nobody is named yet — add yourself under People to restrict channels"
            }
            warn={!state.primary}
            tab="people"
            onOpen={onOpen}
          />
          <StatusRow
            label="Approval channel"
            value={
              state.approvalsTo
                ? "Configured (default routine report target)"
                : "Not set — non-primary approval requests have nowhere to go"
            }
            warn={!state.approvalsTo}
            tab="general"
            onOpen={onOpen}
          />
        </ul>
      </Section>

      <Section
        title="Rules after a suspected injection"
        hint="Once untrusted content triggers an injection signal, these actions are held until you trust the flagged result. In browser chats you are asked to confirm each call once; in subagents, routines, heartbeats, and channels they are refused."
      >
        <ul className="space-y-1.5">
          {state.rules.map((rule) => (
            <li
              key={rule.name}
              className="rounded-xl border border-line bg-raised/40 px-3 py-2 text-sm"
            >
              <span className="font-mono text-xs text-fg">{rule.name}</span>
              <span className="mt-0.5 block text-xs text-fg-faint">
                {RULE_TEXT[rule.name] ?? rule.why}
              </span>
            </li>
          ))}
        </ul>
      </Section>

      <Section
        title="Routine exemptions"
        hint="A routine that legitimately reads untrusted content and acts on it (such as reading logs and pushing a fix) can be exempted per rule. Everything an exemption allows is logged in Audit."
      >
        {state.routines.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-xs text-fg-faint">
            No routines configured yet.
          </p>
        ) : (
          <div className="space-y-2">
            {state.routines.map((routine) => (
              <RoutineGroup
                key={routine.id}
                name={routine.name}
                summary={
                  routine.exempt.length === 0
                    ? "All rules hold"
                    : routine.exempt.length === state.rules.length
                      ? "All rules exempt"
                      : `Exempt: ${routine.exempt.join(", ")}`
                }
              >
                {state.rules.map((rule) => {
                  const holds = !routine.exempt.includes(rule.name);
                  return (
                    <SwitchRow
                      key={rule.name}
                      title={rule.name}
                      detail={RULE_TEXT[rule.name] ?? rule.why}
                      on={holds}
                      onChange={(nextHolds) => {
                        const before = routine.exempt;
                        const exempt = nextHolds
                          ? before.filter((n) => n !== rule.name)
                          : [...before, rule.name];
                        const setEx = (list: string[]) => (s: GuardState) => ({
                          ...s,
                          routines: s.routines.map((r) =>
                            r.id === routine.id ? { ...r, exempt: list } : r
                          ),
                        });
                        void change(setEx(exempt), setEx(before), () =>
                          api.setGuardRoutine(routine.id, exempt)
                        );
                      }}
                    />
                  );
                })}
              </RoutineGroup>
            ))}
          </div>
        )}
      </Section>

      <Section
        title="Outside content (MCP servers)"
        hint="MCP server output is wrapped and scanned as outside content by default. Mark self-hosted internal servers as trusted to skip wrapping; browser servers are always untrusted."
      >
        {state.servers.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-xs text-fg-faint">
            No MCP servers configured.{" "}
            <button
              type="button"
              className="text-accent hover:underline"
              onClick={() => onOpen("mcp")}
            >
              Configure MCP
            </button>
          </p>
        ) : (
          <div className="space-y-1.5">
            {state.servers.map((server) =>
              server.browser ? (
                <div
                  key={server.name}
                  className="rounded-xl border border-line bg-raised/40 px-3 py-2.5 text-sm text-fg"
                >
                  <span className="font-mono text-xs">{server.name}</span>
                  <span className="mt-0.5 block text-xs text-fg-faint">
                    Browser pages can be written by anyone — always treated as outside content.
                  </span>
                </div>
              ) : (
                <SwitchRow
                  key={server.name}
                  title={server.name}
                  detail={
                    server.trusted
                      ? "Trusted internal server: output is neither wrapped nor scanned."
                      : "Outside content: output is wrapped and scanned for prompt injection."
                  }
                  on={server.trusted}
                  onChange={(trusted) => {
                    const setSrv = (val: boolean) => (s: GuardState) => ({
                      ...s,
                      servers: s.servers.map((one) =>
                        one.name === server.name ? { ...one, trusted: val } : one
                      ),
                    });
                    void change(setSrv(trusted), setSrv(!trusted), () =>
                      api.setGuardServer(server.name, trusted)
                    );
                  }}
                />
              )
            )}
          </div>
        )}
      </Section>

      <Section
        title="Sites the agent's browser tools may reach"
        hint="One domain per line; *.example.com covers subdomains. Leave empty to allow any site."
      >
        <textarea
          rows={4}
          value={allowText}
          onChange={(e) => setAllowText(e.target.value)}
          placeholder={"github.com\n*.docs.example.com"}
          spellCheck={false}
          className="w-full rounded-xl border border-line bg-raised/60 px-3 py-2 font-mono text-xs text-fg outline-none placeholder:text-fg-faint focus:border-accent/60"
        />
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={primaryCls}
            disabled={savingAllow || allowText === allowSaved}
            onClick={() => void saveAllowlist()}
          >
            {savingAllow ? "Saving…" : "Save allowlist"}
          </button>
          <span className="text-xs text-fg-faint">
            Allowed navigations are logged in Audit; disallowed domains are blocked immediately.
          </span>
        </div>
      </Section>

      <Section
        title="Pending one-off approvals"
        hint="Approvals granted for a single command that have not been spent yet (expire after 15 minutes)."
      >
        {state.approvals.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-xs text-fg-faint">
            No pending one-off approvals.
          </p>
        ) : (
          <ul className="space-y-1.5">
            {state.approvals.map((a) => (
              <li
                key={a.id}
                className="flex items-start gap-3 rounded-xl border border-line bg-raised/40 px-3 py-2 text-sm"
              >
                <div className="min-w-0 flex-1">
                  <span className="text-fg">{a.chat ?? "Deleted chat"}</span>
                  <span className="mt-0.5 block truncate font-mono text-xs text-fg-muted">
                    {a.tool}: {a.subject}
                  </span>
                  <span className="block text-[11px] text-fg-faint">
                    Expires at {formatExpiry(a.expiresAt)}
                  </span>
                </div>
                <button
                  type="button"
                  className={btnCls}
                  onClick={() => {
                    const without = (s: GuardState) => ({
                      ...s,
                      approvals: s.approvals.filter((x) => x.id !== a.id),
                    });
                    const restore = (s: GuardState) => ({
                      ...s,
                      approvals: [a, ...s.approvals],
                    });
                    void change(without, restore, () => api.revokeApproval(a.id));
                  }}
                >
                  Revoke
                </button>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section
        title="Trusted flagged results"
        hint="Flagged tool results you explicitly trusted so they no longer hold their chat back."
      >
        {state.trusted.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-xs text-fg-faint">
            No flagged results have been marked trusted.
          </p>
        ) : (
          <ul className="space-y-1.5">
            {state.trusted.flatMap((group) =>
              group.results.map((res) => (
                <li
                  key={`${group.sessionId}:${res.id}`}
                  className="flex items-start gap-3 rounded-xl border border-line bg-raised/40 px-3 py-2 text-sm"
                >
                  <div className="min-w-0 flex-1">
                    <span className="text-fg">{group.chat ?? "Deleted chat"}</span>
                    <span className="mt-0.5 block text-xs text-fg-muted">
                      {res.tool && <span className="font-mono">{res.tool}</span>}
                      {res.signals?.length ? ` · ${res.signals.join(", ")}` : ""}
                    </span>
                    {res.excerpt && (
                      <span className="mt-0.5 block truncate text-[11px] text-fg-faint">
                        {res.excerpt}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className={btnCls}
                    onClick={() => {
                      const without = (s: GuardState) => ({
                        ...s,
                        trusted: s.trusted
                          .map((g) =>
                            g.sessionId === group.sessionId
                              ? { ...g, results: g.results.filter((r) => r.id !== res.id) }
                              : g
                          )
                          .filter((g) => g.results.length > 0),
                      });
                      const restore = (s: GuardState) => ({
                        ...s,
                        trusted: s.trusted.some((g) => g.sessionId === group.sessionId)
                          ? s.trusted.map((g) =>
                              g.sessionId === group.sessionId
                                ? { ...g, results: [...g.results, res] }
                                : g
                            )
                          : [...s.trusted, { ...group, results: [res] }],
                      });
                      void change(without, restore, () =>
                        api.untrustResult(group.sessionId, res.id)
                      );
                    }}
                  >
                    Un-trust
                  </button>
                </li>
              ))
            )}
          </ul>
        )}
      </Section>

      <Section title="Always on" hint="Built-in invariants that cannot be switched off.">
        <ul className="space-y-1.5">
          {ALWAYS.map((item) => (
            <li
              key={item.title}
              className="rounded-xl border border-line bg-raised/40 px-3 py-2 text-sm"
            >
              <span className="text-fg">{item.title}</span>
              <span className="mt-0.5 block text-xs text-fg-faint">{item.why}</span>
            </li>
          ))}
        </ul>
      </Section>
    </div>
  );
}
