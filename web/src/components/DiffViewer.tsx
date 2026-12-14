import { useMemo, useState } from "react";
import {
  LuArrowLeft,
  LuCheck,
  LuFolderOpen,
  LuMinus,
  LuPlus,
  LuRotateCcw,
} from "react-icons/lu";
import type { GitDiffResult } from "../api";

interface DiffRow {
  kind: "meta" | "hunk" | "add" | "del" | "ctx";
  text: string;
  oldLine?: number;
  newLine?: number;
}

const ROW_CHUNK = 3000;

function parseUnifiedDiff(diff: string): DiffRow[] {
  if (!diff) return [];
  const rows: DiffRow[] = [];
  let oldNum = 0;
  let newNum = 0;

  for (const line of diff.split("\n")) {
    if (line.startsWith("@@ ")) {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
      if (m) {
        oldNum = Number(m[1]);
        newNum = Number(m[2]);
      }
      rows.push({ kind: "hunk", text: line });
    } else if (
      line.startsWith("diff --git ") ||
      line.startsWith("index ") ||
      line.startsWith("--- ") ||
      line.startsWith("+++ ") ||
      line.startsWith("new file mode") ||
      line.startsWith("deleted file mode") ||
      line.startsWith("rename from") ||
      line.startsWith("rename to") ||
      line.startsWith("old mode") ||
      line.startsWith("new mode") ||
      line.startsWith("Binary files ")
    ) {
      rows.push({ kind: "meta", text: line });
    } else if (line.startsWith("+")) {
      rows.push({ kind: "add", text: line.slice(1), newLine: newNum++ });
    } else if (line.startsWith("-")) {
      rows.push({ kind: "del", text: line.slice(1), oldLine: oldNum++ });
    } else if (line.startsWith(" ")) {
      rows.push({ kind: "ctx", text: line.slice(1), oldLine: oldNum++, newLine: newNum++ });
    } else if (line.startsWith("\\ No newline")) {
      rows.push({ kind: "meta", text: line });
    } else if (line.length > 0) {
      rows.push({ kind: "ctx", text: line });
    }
  }
  return rows;
}

export function DiffViewer({
  title,
  subtitle,
  result,
  loading,
  error,
  canStage,
  canUnstage,
  canResolve,
  canDiscard,
  onStage,
  onUnstage,
  onDiscard,
  onOpenInFiles,
  onBack,
}: {
  title: string;
  subtitle?: string;
  result: GitDiffResult | null;
  loading?: boolean;
  error?: string | null;
  canStage?: boolean;
  canUnstage?: boolean;
  canResolve?: boolean;
  canDiscard?: boolean;
  onStage?: () => void;
  onUnstage?: () => void;
  onDiscard?: () => void;
  onOpenInFiles?: () => void;
  onBack: () => void;
}) {
  const [limit, setLimit] = useState(ROW_CHUNK);
  const rows = useMemo(() => parseUnifiedDiff(result?.diff ?? ""), [result?.diff]);
  const visible = rows.slice(0, limit);
  const hasMore = rows.length > limit;

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-canvas">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface px-2.5 py-1.5">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-fg-muted transition hover:bg-fg/10 hover:text-fg"
        >
          <LuArrowLeft className="h-3.5 w-3.5" />
          Back
        </button>
        <div className="min-w-0 flex-1">
          <div className="truncate font-mono text-[11px] font-medium text-fg" title={title}>
            {title}
          </div>
          {subtitle && (
            <div className="truncate text-[10px] text-fg-faint">{subtitle}</div>
          )}
        </div>
        <div className="flex items-center gap-1">
          {canResolve && onStage && (
            <button
              type="button"
              onClick={onStage}
              className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent/10 px-2 py-0.5 text-[11px] text-accent hover:bg-accent/20"
            >
              <LuCheck className="h-3 w-3" />
              Mark resolved
            </button>
          )}
          {canStage && !canResolve && onStage && (
            <button
              type="button"
              onClick={onStage}
              className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              <LuPlus className="h-3 w-3" />
              Stage
            </button>
          )}
          {canUnstage && onUnstage && (
            <button
              type="button"
              onClick={onUnstage}
              className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              <LuMinus className="h-3 w-3" />
              Unstage
            </button>
          )}
          {canDiscard && !canResolve && onDiscard && (
            <button
              type="button"
              onClick={onDiscard}
              className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-danger/80 hover:bg-danger/10 hover:text-danger"
            >
              <LuRotateCcw className="h-3 w-3" />
              Discard
            </button>
          )}
          {onOpenInFiles && (
            <button
              type="button"
              onClick={onOpenInFiles}
              title="Open in Files panel"
              className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:bg-fg/10 hover:text-fg"
            >
              <LuFolderOpen className="h-3 w-3" />
              Open
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto font-mono text-[11px] leading-5">
        {loading ? (
          <div className="p-4 text-center font-sans text-xs text-fg-faint">Loading diff…</div>
        ) : error ? (
          <div className="m-3 rounded-lg bg-danger/10 px-3 py-2 font-sans text-xs text-danger">
            {error}
          </div>
        ) : result?.binary ? (
          <div className="p-6 text-center font-sans text-xs text-fg-subtle">
            Binary file — text diff is not available.
          </div>
        ) : rows.length === 0 ? (
          <div className="p-6 text-center font-sans text-xs text-fg-faint">
            No textual changes to display (file may be empty, renamed without edits, or no longer changed).
          </div>
        ) : (
          <div className="min-w-max">
            {visible.map((row, idx) => {
              if (row.kind === "meta") {
                return (
                  <div
                    key={idx}
                    className="border-y border-line/40 bg-surface/60 px-2.5 py-0.5 text-[10px] text-fg-faint"
                  >
                    {row.text}
                  </div>
                );
              }
              if (row.kind === "hunk") {
                return (
                  <div
                    key={idx}
                    className="bg-accent/10 px-2.5 py-0.5 text-[10px] text-accent"
                  >
                    {row.text}
                  </div>
                );
              }
              const rowBg =
                row.kind === "add"
                  ? "bg-emerald-500/12 text-fg"
                  : row.kind === "del"
                    ? "bg-danger/12 text-fg"
                    : "text-fg-muted";
              const sign = row.kind === "add" ? "+" : row.kind === "del" ? "-" : " ";
              const signTone =
                row.kind === "add"
                  ? "text-emerald-500"
                  : row.kind === "del"
                    ? "text-danger"
                    : "text-fg-faint";

              return (
                <div key={idx} className={`flex ${rowBg}`}>
                  <span className="w-10 shrink-0 select-none border-r border-line/40 px-1.5 text-right text-[10px] text-fg-faint">
                    {row.oldLine ?? ""}
                  </span>
                  <span className="w-10 shrink-0 select-none border-r border-line/40 px-1.5 text-right text-[10px] text-fg-faint">
                    {row.newLine ?? ""}
                  </span>
                  <span className={`w-4 shrink-0 select-none text-center ${signTone}`}>
                    {sign}
                  </span>
                  <span className="whitespace-pre pr-3">{row.text}</span>
                </div>
              );
            })}

            {hasMore && (
              <div className="border-t border-line p-3 text-center font-sans">
                <button
                  type="button"
                  onClick={() => setLimit((n) => n + ROW_CHUNK)}
                  className="rounded-lg border border-line bg-surface px-3 py-1 text-xs text-fg hover:bg-fg/5"
                >
                  Show more ({rows.length - limit} remaining rows)
                </button>
              </div>
            )}

            {result?.truncated && (
              <div className="border-t border-line bg-warn/10 px-3 py-2 font-sans text-xs text-warn">
                Diff truncated at 2 MB.
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
