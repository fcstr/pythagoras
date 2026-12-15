import { useEffect, useRef, useState } from "react";
import { LuCheck, LuMonitor, LuMoon, LuPalette, LuSun } from "react-icons/lu";
import {
  BUILT_IN_PALETTES,
  choosePalette,
  usePalette,
  useResolvedTheme,
  useTheme,
  type Palette,
  type Theme,
} from "../theme";

const OPTIONS: { value: Theme; icon: typeof LuSun; label: string }[] = [
  { value: "light", icon: LuSun, label: "Light" },
  { value: "dark", icon: LuMoon, label: "Dark" },
  { value: "system", icon: LuMonitor, label: "Match system" },
];

function swatchRgb(p: Palette | null, mode: "light" | "dark"): { bg: string; accent: string } {
  if (!p) {
    return mode === "light"
      ? { bg: "rgb(250, 250, 251)", accent: "rgb(8, 145, 178)" }
      : { bg: "rgb(10, 10, 12)", accent: "rgb(34, 211, 238)" };
  }
  const c = p[mode] ?? {};
  const toCss = (t: string | undefined, fallback: string) =>
    t ? `rgb(${t.split(" ").join(", ")})` : fallback;
  return {
    bg: toCss(c.canvas, mode === "light" ? "#fafafa" : "#111"),
    accent: toCss(c.accent, "#22d3ee"),
  };
}

/**
 * Light / Dark / System mode switcher paired with a compact colour-palette
 * picker (Default, Warm, Dusk, Forest, Ocean, Rose, Amber, Mono).
 */
export function ThemeSwitcher() {
  const { theme, setTheme } = useTheme();
  const resolved = useResolvedTheme();
  const palette = usePalette();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={wrapRef} className="relative flex shrink-0 items-center gap-1">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title={`Theme palette: ${palette ? palette.name : "Default"}`}
        aria-label="Choose theme palette"
        aria-expanded={open}
        className={`grid h-7 w-7 place-items-center rounded-lg border transition ${
          open || palette
            ? "border-accent/40 bg-accent/10 text-accent"
            : "border-transparent bg-raised/60 text-fg-faint hover:text-fg-muted"
        }`}
      >
        <LuPalette className="h-3.5 w-3.5" />
      </button>

      <div
        className="flex shrink-0 items-center gap-0.5 rounded-lg bg-raised/60 p-0.5"
        role="radiogroup"
        aria-label="Theme"
      >
        {OPTIONS.map(({ value, icon: Icon, label }) => (
          <button
            key={value}
            role="radio"
            aria-checked={theme === value}
            onClick={() => setTheme(value)}
            title={label}
            aria-label={label}
            className={`grid h-6 w-6 place-items-center rounded-md transition ${
              theme === value
                ? "bg-surface text-fg shadow-sm"
                : "text-fg-faint hover:text-fg-muted"
            }`}
          >
            <Icon className="h-3 w-3" />
          </button>
        ))}
      </div>

      {open && (
        <div className="absolute bottom-full right-0 z-50 mb-2 w-48 overflow-hidden rounded-xl border border-line bg-surface p-1.5 shadow-pop">
          <p className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-faint">
            Colour palette
          </p>
          {[null, ...BUILT_IN_PALETTES].map((p) => {
            const id = p ? p.id : "default";
            const name = p ? p.name : "Default";
            const selected = (palette?.id ?? "default") === id;
            const sw = swatchRgb(p, resolved);
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  choosePalette(p);
                  setOpen(false);
                }}
                className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition ${
                  selected ? "bg-accent/12 text-fg" : "text-fg-muted hover:bg-fg/5 hover:text-fg"
                }`}
              >
                <span
                  className="grid h-4 w-4 shrink-0 place-items-center rounded-full border border-line"
                  style={{ backgroundColor: sw.bg }}
                >
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: sw.accent }}
                  />
                </span>
                <span className="min-w-0 flex-1 truncate">{name}</span>
                {selected && <LuCheck className="h-3.5 w-3.5 shrink-0 text-accent" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
