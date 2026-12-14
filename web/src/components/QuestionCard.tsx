import { useState } from "react";
import { LuCheck, LuChevronDown, LuChevronRight, LuCircleHelp, LuX } from "react-icons/lu";
import { api, type UserQuestion } from "../api";

/**
 * Interactive question card rendered above the composer when an agent calls
 * `ask_user`. Supports single/multi-select options, optional custom text, and
 * minimizing to a compact heading so long questions don't block reading chat.
 */
export function QuestionCard({
  sessionId,
  question,
  onDone,
}: {
  sessionId: string;
  question: UserQuestion;
  onDone: () => void;
}) {
  const [minimized, setMinimized] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [custom, setCustom] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleOption = (opt: string) => {
    if (question.multiple) {
      setSelected((prev) =>
        prev.includes(opt) ? prev.filter((x) => x !== opt) : [...prev, opt],
      );
    } else {
      setSelected((prev) => (prev[0] === opt ? [] : [opt]));
    }
  };

  const canSubmit = selected.length > 0 || custom.trim().length > 0;

  const submit = async () => {
    if (!canSubmit || busy) return;
    setBusy(true);
    setError(null);
    const parts = [...selected, ...(custom.trim() ? [custom.trim()] : [])];
    try {
      await api.answerUserQuestion(sessionId, question.id, {
        selected,
        answer: parts.join(", "),
        cancelled: false,
      });
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const dismiss = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await api.answerUserQuestion(sessionId, question.id, { cancelled: true });
      onDone();
    } catch {
      onDone();
    }
  };

  return (
    <div className="mb-2 rounded-xl border border-accent/35 bg-surface shadow-pop">
      <div className="flex items-center gap-2 px-3 py-2">
        <button
          type="button"
          onClick={() => setMinimized((v) => !v)}
          aria-expanded={!minimized}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          {minimized ? (
            <LuChevronRight className="h-3.5 w-3.5 shrink-0 text-accent" />
          ) : (
            <LuChevronDown className="h-3.5 w-3.5 shrink-0 text-accent" />
          )}
          <LuCircleHelp className="h-3.5 w-3.5 shrink-0 text-accent" />
          <span className="truncate text-xs font-medium text-fg">
            {minimized ? question.question : "Question from agent"}
          </span>
        </button>
        <button
          type="button"
          onClick={() => void dismiss()}
          disabled={busy}
          title="Dismiss question"
          className="rounded p-1 text-fg-faint hover:bg-fg/5 hover:text-fg"
        >
          <LuX className="h-3.5 w-3.5" />
        </button>
      </div>

      {!minimized && (
        <div className="border-t border-line px-3 pb-3 pt-2.5 space-y-2.5">
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-fg">{question.question}</p>

          {question.options.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {question.options.map((opt) => {
                const active = selected.includes(opt);
                return (
                  <button
                    key={opt}
                    type="button"
                    onClick={() => toggleOption(opt)}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition ${
                      active
                        ? "border-accent/50 bg-accent/15 text-accent"
                        : "border-line bg-raised/60 text-fg-muted hover:border-accent/30 hover:text-fg"
                    }`}
                  >
                    {active && <LuCheck className="h-3 w-3 shrink-0" />}
                    {opt}
                  </button>
                );
              })}
            </div>
          )}

          {question.allowCustom && (
            <input
              value={custom}
              onChange={(e) => setCustom(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void submit();
                }
              }}
              placeholder={
                question.options.length > 0 ? "Or type a custom answer…" : "Type your answer…"
              }
              className="w-full rounded-lg border border-line bg-raised/60 px-3 py-1.5 text-xs outline-none placeholder:text-fg-faint focus:border-accent/60"
            />
          )}

          {error && <p className="text-xs text-danger">{error}</p>}

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => void dismiss()}
              disabled={busy}
              className="rounded-lg px-2.5 py-1 text-xs text-fg-muted hover:bg-fg/5"
            >
              Skip
            </button>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={!canSubmit || busy}
              className="inline-flex items-center gap-1 rounded-lg bg-accent/15 px-3 py-1 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 hover:bg-accent/25 disabled:opacity-40"
            >
              <LuCheck className="h-3.5 w-3.5" />
              Answer
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
