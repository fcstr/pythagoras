import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  LuCopy,
  LuDatabase,
  LuDownload,
  LuPlus,
  LuRefreshCw,
  LuSearch,
  LuTrash2,
} from "react-icons/lu";
import { api, type BackupInfo, type LogLevel, type LogLine } from "../api";

const RANK: Record<LogLevel, number> = { debug: 0, info: 1, warn: 2, error: 3 };
const TONE: Record<LogLevel, string> = {
  debug: "text-fg-faint",
  info: "text-fg-muted",
  warn: "text-warn",
  error: "text-danger",
};

const FILTERS: { id: "all" | "warn" | "error"; label: string }[] = [
  { id: "all", label: "Everything" },
  { id: "warn", label: "Warnings & errors" },
  { id: "error", label: "Errors" },
];

function fmtClock(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour12: false });
  } catch {
    return iso;
  }
}

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function LogsPanel({ onError }: { onError: (msg: string) => void }) {
  const [lines, setLines] = useState<LogLine[]>([]);
  const [filter, setFilter] = useState<"all" | "warn" | "error">("all");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [level, setLevel] = useState<string>("info");
  const [copied, setCopied] = useState(false);

  const [backups, setBackups] = useState<BackupInfo[]>([]);
  const [backupDir, setBackupDir] = useState("");
  const [backupBusy, setBackupBusy] = useState(false);

  const bootRef = useRef("");
  const lastIdRef = useRef(0);
  const hadRef = useRef(false);
  const busyRef = useRef(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const atEndRef = useRef(true);

  const loadLogs = useCallback(async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      const first = !hadRef.current;
      let res = await api.logs(first ? { limit: 2000 } : { since: lastIdRef.current });
      const reset = !first && (res.boot !== bootRef.current || res.gap);
      if (reset) res = await api.logs({ limit: 2000 });
      bootRef.current = res.boot;
      setLevel(res.level);
      if (res.lines.length) {
        lastIdRef.current = res.lines[res.lines.length - 1].id;
      } else if (first || reset) {
        lastIdRef.current = res.last;
      }
      if (first || reset) {
        setLines(res.lines);
      } else if (res.lines.length) {
        setLines((prev) => [...prev, ...res.lines].slice(-res.keep));
      }
      hadRef.current = true;
    } catch (e) {
      onError((e as Error).message);
    } finally {
      busyRef.current = false;
      setLoading(false);
    }
  }, [onError]);

  const loadBackups = useCallback(async () => {
    try {
      const r = await api.backups();
      setBackupDir(r.dir);
      setBackups(r.backups);
    } catch (e) {
      onError((e as Error).message);
    }
  }, [onError]);

  useEffect(() => {
    void loadLogs();
    void loadBackups();
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") void loadLogs();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [loadLogs, loadBackups]);

  const visible = useMemo(() => {
    const minRank = filter === "error" ? RANK.error : filter === "warn" ? RANK.warn : RANK.debug;
    const q = query.trim().toLowerCase();
    return lines.filter(
      (l) => RANK[l.level] >= minRank && (!q || l.text.toLowerCase().includes(q)),
    );
  }, [lines, filter, query]);

  useEffect(() => {
    if (atEndRef.current && boxRef.current) {
      boxRef.current.scrollTop = boxRef.current.scrollHeight;
    }
  }, [visible.length]);

  const copyLogs = async () => {
    try {
      const text = visible.map((l) => `${l.at} [${l.level.toUpperCase()}] ${l.text}`).join("\n");
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard unavailable
    }
  };

  const makeBackup = async () => {
    setBackupBusy(true);
    try {
      const r = await api.createBackup("manual");
      setBackups(r.backups);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBackupBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <section>
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-medium text-fg">Server logs</h3>
            <p className="text-xs text-fg-faint">
              Live ring buffer (level: <code className="font-mono">{level}</code>, {lines.length}{" "}
              lines captured since last boot).
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => void copyLogs()}
              className="inline-flex items-center gap-1 rounded-lg border border-line bg-raised/60 px-2.5 py-1 text-xs text-fg-muted hover:text-fg"
            >
              <LuCopy className="h-3 w-3" /> {copied ? "Copied" : "Copy"}
            </button>
            <a
              href="/api/logs/download"
              download
              className="inline-flex items-center gap-1 rounded-lg border border-line bg-raised/60 px-2.5 py-1 text-xs text-fg-muted hover:text-fg"
            >
              <LuDownload className="h-3 w-3" /> Download
            </a>
          </div>
        </div>

        <div className="mb-2 flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setFilter(f.id)}
                className={`rounded-lg px-2.5 py-1 text-xs transition ${
                  filter === f.id
                    ? "bg-accent/12 text-accent ring-1 ring-inset ring-accent/25"
                    : "bg-fg/5 text-fg-muted hover:bg-fg/10"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
          <div className="relative min-w-0 flex-1 basis-40">
            <LuSearch className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter logs…"
              className="w-full rounded-lg border border-line bg-raised/60 py-1 pl-8 pr-2.5 text-xs text-fg outline-none placeholder:text-fg-faint focus:border-accent/60"
            />
          </div>
        </div>

        <div
          ref={boxRef}
          onScroll={() => {
            const el = boxRef.current;
            if (!el) return;
            atEndRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 32;
          }}
          className="h-64 overflow-y-auto rounded-xl border border-line bg-canvas p-2.5 font-mono text-[11px] leading-relaxed"
        >
          {loading ? (
            <p className="flex items-center gap-2 text-fg-subtle">
              <LuRefreshCw className="h-3 w-3 animate-spin" /> Loading logs…
            </p>
          ) : visible.length === 0 ? (
            <p className="text-fg-faint">No matching log lines.</p>
          ) : (
            visible.map((l) => (
              <div key={l.id} className="flex gap-2 whitespace-pre-wrap break-all">
                <span className="shrink-0 select-none text-fg-faint">{fmtClock(l.at)}</span>
                <span className={TONE[l.level]}>{l.text}</span>
              </div>
            ))
          )}
        </div>
      </section>

      <section>
        <div className="mb-2.5 flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-sm font-medium text-fg">
              <LuDatabase className="h-4 w-4 text-accent" /> Database backups
            </h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Online SQLite snapshots stored in{" "}
              <code className="font-mono">{backupDir || "<DATA_DIR>/backups"}</code> (keeps last
              20).
            </p>
          </div>
          <button
            type="button"
            disabled={backupBusy}
            onClick={() => void makeBackup()}
            className="inline-flex items-center gap-1 rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 hover:bg-accent/25 disabled:opacity-40"
          >
            <LuPlus className="h-3.5 w-3.5" /> {backupBusy ? "Backing up…" : "Backup now"}
          </button>
        </div>

        {backups.length === 0 ? (
          <p className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-xs text-fg-faint">
            No backups yet. Click &ldquo;Backup now&rdquo; to snapshot the database safely while
            running.
          </p>
        ) : (
          <ul className="space-y-1.5">
            {backups.map((b) => (
              <li
                key={b.name}
                className="flex items-center gap-2 rounded-xl border border-line bg-raised/40 px-3 py-2 text-xs"
              >
                <span className="min-w-0 flex-1 truncate font-mono text-fg">{b.name}</span>
                <span className="shrink-0 tabular-nums text-fg-faint">{fmtSize(b.size)}</span>
                <a
                  href={`/api/backups/${encodeURIComponent(b.name)}/download`}
                  download={b.name}
                  title="Download backup"
                  className="rounded p-1 text-fg-muted hover:bg-fg/10 hover:text-fg"
                >
                  <LuDownload className="h-3.5 w-3.5" />
                </a>
                <button
                  type="button"
                  title="Delete backup"
                  aria-label={`Delete ${b.name}`}
                  onClick={async () => {
                    try {
                      const r = await api.deleteBackup(b.name);
                      setBackups(r.backups);
                    } catch (e) {
                      onError((e as Error).message);
                    }
                  }}
                  className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
