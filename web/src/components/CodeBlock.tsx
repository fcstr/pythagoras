import {
  isValidElement,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { LuCheck, LuCopy, LuDownload } from "react-icons/lu";

const LANG_EXT: Record<string, string> = {
  javascript: "js",
  js: "js",
  jsx: "jsx",
  typescript: "ts",
  ts: "ts",
  tsx: "tsx",
  python: "py",
  py: "py",
  bash: "sh",
  sh: "sh",
  shell: "sh",
  zsh: "sh",
  json: "json",
  yaml: "yml",
  yml: "yml",
  toml: "toml",
  html: "html",
  xml: "xml",
  css: "css",
  scss: "scss",
  sql: "sql",
  markdown: "md",
  md: "md",
  rust: "rs",
  rs: "rs",
  go: "go",
  java: "java",
  kotlin: "kt",
  swift: "swift",
  c: "c",
  cpp: "cpp",
  "c++": "cpp",
  csharp: "cs",
  cs: "cs",
  ruby: "rb",
  php: "php",
  dockerfile: "Dockerfile",
  diff: "diff",
  patch: "patch",
  csv: "csv",
  svg: "svg",
  txt: "txt",
};

function detectLanguage(children: ReactNode): string {
  if (isValidElement<{ className?: string }>(children)) {
    const cls = children.props?.className || "";
    const match = /\blanguage-([a-z0-9_+-]+)\b/i.exec(cls);
    if (match) return match[1].toLowerCase();
  }
  return "";
}

function downloadFilename(lang: string): string {
  if (!lang) return "snippet.txt";
  if (lang === "dockerfile") return "Dockerfile";
  const ext = LANG_EXT[lang] || lang.replace(/[^a-z0-9]/g, "") || "txt";
  return `snippet.${ext}`;
}

/**
 * Custom fenced `<pre>` renderer for Streamdown replies with one-click Copy
 * and Download actions.
 */
export function CodeBlock({ children, className, ...rest }: ComponentProps<"pre">) {
  const preRef = useRef<HTMLPreElement>(null);
  const [copied, setCopied] = useState(false);
  const lang = detectLanguage(children);

  const getText = () => preRef.current?.innerText ?? "";

  const copy = async () => {
    const text = getText();
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard blocked in insecure context.
    }
  };

  const download = () => {
    const text = getText();
    if (!text) return;
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = downloadFilename(lang);
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="group/code relative my-2 overflow-hidden rounded-xl border border-line bg-raised/60">
      <div className="flex items-center justify-between border-b border-line/70 bg-surface/60 px-3 py-1 text-[11px] text-fg-faint">
        <span className="font-mono">{lang || "code"}</span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => void copy()}
            title="Copy code"
            aria-label="Copy code"
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-fg-muted transition hover:bg-fg/10 hover:text-fg"
          >
            {copied ? (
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
          <button
            type="button"
            onClick={download}
            title={`Download ${downloadFilename(lang)}`}
            aria-label="Download code"
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-fg-muted transition hover:bg-fg/10 hover:text-fg"
          >
            <LuDownload className="h-3 w-3" />
            <span>Download</span>
          </button>
        </div>
      </div>
      <pre
        ref={preRef}
        {...rest}
        className={`overflow-x-auto p-3 text-xs leading-relaxed ${className ?? ""}`}
      >
        {children}
      </pre>
    </div>
  );
}
