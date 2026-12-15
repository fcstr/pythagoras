import { useEffect, useState, type ReactNode } from "react";
import { LuPlus, LuRefreshCw, LuTrash2 } from "react-icons/lu";
import {
  api,
  type SandboxAccess,
  type SandboxPolicy,
  type SandboxReport,
  type SandboxState,
} from "../api";

const ACCESS: { value: SandboxAccess; label: string }[] = [
  { value: "none", label: "No access" },
  { value: "read", label: "Read-only" },
  { value: "write", label: "Read & write" },
];

const inputCls =
  "rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 text-xs text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const btnCls =
  "rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 text-xs text-fg-muted transition hover:border-accent/40 hover:text-fg disabled:opacity-40";
const ghostCls =
  "rounded-lg px-2 py-1 text-xs text-fg-muted transition hover:bg-fg/10 hover:text-fg";
const primaryCls =
  "rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";

function Section({
  title,
  hint,
  action,
  children,
}: {
  title: string;
  hint?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="mb-6">
      <div className="mb-2.5 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-medium text-fg">{title}</h3>
          {hint && <p className="mt-0.5 text-xs text-fg-faint">{hint}</p>}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
      {children}
    </section>
  );
}

export function SandboxSettings({ onError }: { onError: (message: string) => void }) {
  const [state, setState] = useState<SandboxState | null>(null);
  const [draft, setDraft] = useState<SandboxPolicy | null>(null);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<SandboxReport | null>(null);
  const [chats, setChats] = useState<{ reloaded: number; waiting: number } | null>(null);

  useEffect(() => {
    api
      .sandbox()
      .then((s) => {
        setState(s);
        setDraft(s.policy);
        setReport(s.lastReport);
      })
      .catch((e) => onError((e as Error).message));
  }, [onError]);

  if (!state || !draft) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading sandbox settings…
      </p>
    );
  }

  const changed = JSON.stringify(draft) !== JSON.stringify(state.policy);
  const update = (patch: Partial<SandboxPolicy>) => setDraft({ ...draft, ...patch });

  const save = async () => {
    setBusy(true);
    try {
      const r = await api.setSandbox(draft);
      setState({ ...state, policy: r.policy, lastReport: r.report });
      setDraft(r.policy);
      setReport(r.report);
      setChats(r.chats);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <Section
        title="OS Sandbox"
        hint="Kernel-enforced filesystem permissions and per-agent unprivileged Linux users."
      >
        {!state.available && (
          <p
            role="status"
            className="mb-3 rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn"
          >
            {state.reason}
          </p>
        )}
        <div className="flex items-start justify-between gap-3 rounded-xl border border-line bg-raised/40 p-3.5">
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-fg">Run agents in the OS sandbox</p>
            <p className="mt-0.5 text-xs text-fg-faint">
              Shell commands and file tools run as each agent's own unprivileged Linux user (
              <code>pi-agent-*</code>) with a scrubbed environment (no portal secrets or API keys)
              and project code untrusted (<code>--no-approve</code>).
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={draft.enabled}
            aria-label="Run agents in the OS sandbox"
            disabled={!state.available}
            onClick={() => update({ enabled: !draft.enabled })}
            className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition disabled:opacity-40 ${
              draft.enabled ? "bg-accent" : "bg-raised ring-1 ring-inset ring-line"
            }`}
          >
            <span
              className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
                draft.enabled ? "left-[1.125rem]" : "left-0.5"
              }`}
            />
          </button>
        </div>
      </Section>

      <Section
        title="Path rules"
        hint="The most specific path wins. Unlisted paths keep their default OS permissions (usually readable, not writable)."
        action={
          <button
            type="button"
            className={ghostCls}
            onClick={() => update({ rules: state.defaults.rules })}
          >
            Reset to defaults
          </button>
        }
      >
        <div className="space-y-2">
          {draft.rules.map((rule, i) => (
            <div key={i} className="flex flex-wrap items-start gap-2">
              <div className="min-w-0 flex-1 basis-56">
                <input
                  aria-label="Path"
                  className={`${inputCls} w-full font-mono`}
                  value={rule.path}
                  onChange={(e) =>
                    update({
                      rules: draft.rules.map((r, j) =>
                        j === i ? { ...r, path: e.target.value } : r
                      ),
                    })
                  }
                />
                {rule.note && <p className="mt-0.5 text-[11px] text-fg-faint">{rule.note}</p>}
              </div>
              <select
                aria-label="Access"
                className={`${inputCls} w-32`}
                value={rule.access}
                onChange={(e) =>
                  update({
                    rules: draft.rules.map((r, j) =>
                      j === i ? { ...r, access: e.target.value as SandboxAccess } : r
                    ),
                  })
                }
              >
                {ACCESS.map((a) => (
                  <option key={a.value} value={a.value} className="bg-surface text-fg">
                    {a.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className={btnCls}
                aria-label="Remove this path"
                onClick={() => update({ rules: draft.rules.filter((_, j) => j !== i) })}
              >
                <LuTrash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
          <button
            type="button"
            className={ghostCls}
            onClick={() => update({ rules: [...draft.rules, { path: "/", access: "read" }] })}
          >
            <LuPlus className="mr-1 inline h-3.5 w-3.5" /> Add a path
          </button>
        </div>
      </Section>

      <Section
        title="Trusted commands"
        hint={
          <>
            Scripts in <code className="font-mono">{state.trustedDir}</code> that agents can run
            via <code>sudo</code> as <code>pi-tools</code> without modifying them. Only{" "}
            <code>pi-tools</code> can read keys in{" "}
            <code className="font-mono">{state.secretsDir}</code>. Scripts already in{" "}
            <code className="font-mono">{state.binDir}</code> are moved in automatically.
          </>
        }
      >
        <div className="space-y-2">
          {draft.trusted.map((cmd, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <input
                aria-label="Command name"
                placeholder="command"
                className={`${inputCls} w-40 font-mono`}
                value={cmd.name}
                onChange={(e) =>
                  update({
                    trusted: draft.trusted.map((c, j) =>
                      j === i ? { ...c, name: e.target.value } : c
                    ),
                  })
                }
              />
              <input
                aria-label="Script filename"
                placeholder="script filename (defaults to command)"
                className={`${inputCls} min-w-0 flex-1 font-mono`}
                value={cmd.script.replace(`${state.trustedDir}/`, "")}
                onChange={(e) =>
                  update({
                    trusted: draft.trusted.map((c, j) =>
                      j === i ? { ...c, script: e.target.value } : c
                    ),
                  })
                }
              />
              <button
                type="button"
                className={btnCls}
                aria-label="Remove this command"
                onClick={() => update({ trusted: draft.trusted.filter((_, j) => j !== i) })}
              >
                <LuTrash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
          <button
            type="button"
            className={ghostCls}
            onClick={() => update({ trusted: [...draft.trusted, { name: "", script: "" }] })}
          >
            <LuPlus className="mr-1 inline h-3.5 w-3.5" /> Add a command
          </button>
        </div>
      </Section>

      <div className="mb-6 flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={primaryCls}
          disabled={busy || !changed}
          onClick={() => void save()}
        >
          {busy ? "Applying…" : "Save and apply"}
        </button>
        <span className="text-xs text-fg-faint">
          Applying updates owners and permissions recursively under read/write rules and restarts
          idle open sessions.
        </span>
      </div>

      {report && (
        <Section title="Last applied">
          {report.warnings.length > 0 && (
            <ul className="mb-2 space-y-1 text-xs text-warn">
              {report.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
          {chats && (chats.reloaded > 0 || chats.waiting > 0) && (
            <p className="mb-2 text-xs text-fg-muted">
              Open chats reloaded: {chats.reloaded}. Still busy (will switch after current turn):{" "}
              {chats.waiting}.
            </p>
          )}
          <details className="text-xs text-fg-muted">
            <summary className="cursor-pointer">What was done ({report.done.length})</summary>
            <ul className="mt-1 space-y-0.5 font-mono text-[11px] text-fg-faint">
              {report.done.map((d, i) => (
                <li key={i}>{d}</li>
              ))}
            </ul>
          </details>
        </Section>
      )}

      <Section title="Scope & limits">
        <p className="text-xs text-fg-faint">
          Covers pi's built-in shell and file tools (<code>bash</code>, <code>read</code>,{" "}
          <code>write</code>, <code>edit</code>, <code>ls</code>, <code>grep</code>,{" "}
          <code>find</code>) in chats, subagents, heartbeats, and routines. External MCP servers
          started by pi and the interactive Terminal panel (which belongs to you) continue running
          as the portal's user. The Docker container executor isolates whole tasks in containers
          instead.
        </p>
      </Section>
    </div>
  );
}
