import { useCallback, useEffect, useState } from "react";
import { LuCheck, LuPencil, LuPlus, LuRefreshCw, LuTrash2 } from "react-icons/lu";
import { api, type ChatMode, type ToolInfo } from "../api";
import { ConfirmDialog } from "./Modal";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm outline-none transition placeholder:text-fg-faint focus:border-accent/60";

export function ModesPanel({ onError }: { onError: (msg: string) => void }) {
  const [modes, setModes] = useState<ChatMode[]>([]);
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<ChatMode | "new" | null>(null);
  const [pendingDelete, setPendingDelete] = useState<ChatMode | null>(null);

  const load = useCallback(() => {
    api
      .modes()
      .then((r) => {
        setModes(r.modes);
        setTools(r.tools);
      })
      .catch((e) => onError((e as Error).message))
      .finally(() => setLoading(false));
  }, [onError]);

  useEffect(load, [load]);

  if (loading) {
    return <p className="py-8 text-center text-sm text-fg-subtle">Loading…</p>;
  }

  if (editing) {
    return (
      <ModeEditor
        mode={editing === "new" ? null : editing}
        tools={tools}
        onCancel={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          load();
        }}
        onError={onError}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-fg">Chat modes</p>
          <p className="text-xs text-fg-muted">
            Switch modes per chat or assign a mode when spawning a subagent (e.g.{" "}
            <code>mode=&quot;plan&quot;</code> for read-only reviewers).
          </p>
        </div>
        <button
          type="button"
          onClick={() => setEditing("new")}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent/20"
        >
          <LuPlus className="h-3.5 w-3.5" /> New mode
        </button>
      </div>

      <ul className="space-y-2">
        {modes.map((m) => (
          <li
            key={m.id}
            className="rounded-xl border border-line bg-raised/40 px-4 py-3"
          >
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-fg">{m.name}</span>
                  <span className="font-mono text-[10px] text-fg-faint">{m.id}</span>
                  {m.builtin && (
                    <span className="rounded bg-fg/5 px-1.5 py-0.5 text-[10px] text-fg-subtle">
                      built-in
                    </span>
                  )}
                  {m.temperature !== null && (
                    <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[10px] text-accent">
                      temp {m.temperature}
                    </span>
                  )}
                  {m.toolsOff.length > 0 && (
                    <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn">
                      {m.toolsOff.length} tool{m.toolsOff.length === 1 ? "" : "s"} off
                    </span>
                  )}
                  {m.toolsOn.length > 0 && (
                    <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[10px] text-accent">
                      +{m.toolsOn.length} opt-in
                    </span>
                  )}
                </div>
                {m.description && (
                  <p className="mt-0.5 text-xs text-fg-muted">{m.description}</p>
                )}
              </div>

              {!m.builtin && (
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setEditing(m)}
                    className="rounded p-1.5 text-fg-subtle hover:bg-fg/5 hover:text-fg"
                    title="Edit mode"
                  >
                    <LuPencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setPendingDelete(m)}
                    className="rounded p-1.5 text-fg-subtle hover:bg-danger/10 hover:text-danger"
                    title="Delete mode"
                  >
                    <LuTrash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
            </div>
          </li>
        ))}
      </ul>

      {pendingDelete && (
        <ConfirmDialog
          title={`Delete mode "${pendingDelete.name}"?`}
          message="Chats currently using this mode will fall back to Standard."
          confirmLabel="Delete mode"
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => {
            const id = pendingDelete.id;
            setPendingDelete(null);
            api
              .deleteMode(id)
              .then(load)
              .catch((e) => onError((e as Error).message));
          }}
        />
      )}
    </div>
  );
}

function ModeEditor({
  mode,
  tools,
  onCancel,
  onSaved,
  onError,
}: {
  mode: ChatMode | null;
  tools: ToolInfo[];
  onCancel: () => void;
  onSaved: () => void;
  onError: (msg: string) => void;
}) {
  const [name, setName] = useState(mode?.name ?? "");
  const [description, setDescription] = useState(mode?.description ?? "");
  const [instructions, setInstructions] = useState(mode?.instructions ?? "");
  const [toolsOff, setToolsOff] = useState<string[]>(mode?.toolsOff ?? []);
  const [toolsOn, setToolsOn] = useState<string[]>(mode?.toolsOn ?? []);
  const [provider, setProvider] = useState(mode?.provider ?? "");
  const [model, setModel] = useState(mode?.model ?? "");
  const [thinkingLevel, setThinkingLevel] = useState(mode?.thinkingLevel ?? "");
  const [tempText, setTempText] = useState(
    mode?.temperature != null ? String(mode.temperature) : "",
  );
  const [saving, setSaving] = useState(false);

  const toggleOff = (toolName: string) => {
    setToolsOff((prev) =>
      prev.includes(toolName) ? prev.filter((x) => x !== toolName) : [...prev, toolName],
    );
  };

  const toggleOn = (toolName: string) => {
    setToolsOn((prev) =>
      prev.includes(toolName) ? prev.filter((x) => x !== toolName) : [...prev, toolName],
    );
  };

  const submit = async () => {
    if (!name.trim() || saving) return;
    setSaving(true);
    try {
      const temperature = tempText.trim() ? Number(tempText.trim()) : null;
      const payload = {
        name: name.trim(),
        description: description.trim(),
        instructions,
        toolsOff,
        toolsOn,
        provider: provider.trim() || null,
        model: model.trim() || null,
        thinkingLevel: thinkingLevel.trim() || null,
        temperature,
      };
      if (mode) await api.updateMode(mode.id, payload);
      else await api.createMode(payload);
      onSaved();
    } catch (e) {
      onError((e as Error).message);
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <h3 className="text-sm font-medium text-fg">
        {mode ? `Edit mode · ${mode.name}` : "New custom mode"}
      </h3>

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs text-fg-muted">
          Name
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Security Reviewer, Fast Triager"
            className={`${inputCls} mt-1`}
          />
        </label>
        <label className="block text-xs text-fg-muted">
          Temperature <span className="text-fg-faint">(0.0–2.0, optional)</span>
          <input
            type="number"
            step="0.1"
            min="0"
            max="2"
            value={tempText}
            onChange={(e) => setTempText(e.target.value)}
            placeholder="default"
            className={`${inputCls} mt-1`}
          />
        </label>
      </div>

      <label className="block text-xs text-fg-muted">
        Description
        <input
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Short summary shown in the mode picker"
          className={`${inputCls} mt-1`}
        />
      </label>

      <label className="block text-xs text-fg-muted">
        Mode instructions <span className="text-fg-faint">(appended to system prompt)</span>
        <textarea
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
          rows={6}
          placeholder="How the agent should behave when this mode is active."
          className={`${inputCls} mt-1 resize-y font-mono text-xs`}
        />
      </label>

      <div>
        <p className="text-xs text-fg-muted">Tools disabled in this mode</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {tools
            .filter((t) => t.group !== "Semantic")
            .map((t) => {
              const disabled = toolsOff.includes(t.name);
              return (
                <button
                  key={t.name}
                  type="button"
                  onClick={() => toggleOff(t.name)}
                  title={t.description}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] transition ${
                    disabled
                      ? "border-warn/40 bg-warn/15 text-warn line-through"
                      : "border-line bg-raised/50 text-fg-muted hover:text-fg"
                  }`}
                >
                  {t.name}
                </button>
              );
            })}
        </div>
      </div>

      {tools.some((t) => t.group === "Semantic") && (
        <div>
          <p className="text-xs text-fg-muted">
            Opt-in Semantic vector-space tools enabled in this mode
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {tools
              .filter((t) => t.group === "Semantic")
              .map((t) => {
                const enabled = toolsOn.includes(t.name);
                return (
                  <button
                    key={t.name}
                    type="button"
                    onClick={() => toggleOn(t.name)}
                    title={t.description}
                    className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] transition ${
                      enabled
                        ? "border-accent/50 bg-accent/15 text-accent"
                        : "border-line bg-raised/50 text-fg-faint hover:text-fg"
                    }`}
                  >
                    {enabled ? "+ " : ""}
                    {t.name}
                  </button>
                );
              })}
          </div>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block text-xs text-fg-muted">
          Provider <span className="text-fg-faint">(optional)</span>
          <input
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            placeholder="inherit"
            className={`${inputCls} mt-1 font-mono text-xs`}
          />
        </label>
        <label className="block text-xs text-fg-muted">
          Model ID <span className="text-fg-faint">(optional)</span>
          <input
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="inherit"
            className={`${inputCls} mt-1 font-mono text-xs`}
          />
        </label>
        <label className="block text-xs text-fg-muted">
          Thinking level <span className="text-fg-faint">(optional)</span>
          <input
            value={thinkingLevel}
            onChange={(e) => setThinkingLevel(e.target.value)}
            placeholder="inherit"
            className={`${inputCls} mt-1 font-mono text-xs`}
          />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!name.trim() || saving}
          className="inline-flex items-center gap-1.5 rounded-lg bg-accent/12 px-3 py-2 text-sm text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent/20 disabled:opacity-40"
        >
          {saving ? <LuRefreshCw className="h-4 w-4 animate-spin" /> : <LuCheck className="h-4 w-4" />}
          {mode ? "Save mode" : "Create mode"}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded-lg bg-fg/5 px-3 py-2 text-sm text-fg-muted hover:bg-fg/10"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
