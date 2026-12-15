import { useEffect, useState, useSyncExternalStore } from "react";
import {
  BUILT_IN_PALETTES,
  TOKENS,
  coloursOf,
  toTriplet,
  type Colours,
  type Palette,
  type Token,
} from "./theme-palettes";

export { BUILT_IN_PALETTES, TOKENS, coloursOf, toTriplet, type Colours, type Palette, type Token };

/**
 * Light, dark, or whatever the machine is set to — plus optional curated colour
 * palettes (Warm, Dusk, Forest, Ocean, Rose, Amber, Mono).
 */
export type Theme = "light" | "dark" | "system";

const KEY = "pythagoras.theme";
const PALETTE_KEY = "pythagoras.palette";

const hasBrowser = () => typeof window !== "undefined" && typeof document !== "undefined";
const media = () => window.matchMedia("(prefers-color-scheme: light)");

export const resolve = (theme: Theme): "light" | "dark" =>
  theme === "system" ? (hasBrowser() && media().matches ? "light" : "dark") : theme;

function readLocal(k: string): string | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage.getItem(k) : null;
  } catch {
    return null;
  }
}

function writeLocal(k: string, value: string | null): void {
  try {
    if (typeof localStorage === "undefined") return;
    if (value === null) localStorage.removeItem(k);
    else localStorage.setItem(k, value);
  } catch {
    // Private mode or full quota.
  }
}

export function storedPalette(): Palette | null {
  try {
    const raw = readLocal(PALETTE_KEY);
    if (!raw) return null;
    const kept = JSON.parse(raw);
    const light = coloursOf(kept?.light);
    const dark = coloursOf(kept?.dark);
    if (typeof kept?.id !== "string" || typeof kept.name !== "string" || !light || !dark) {
      return null;
    }
    return { id: kept.id, name: kept.name, light, dark };
  } catch {
    return null;
  }
}

let activePalette: Palette | null = storedPalette();
const paletteWatchers = new Set<() => void>();

function paintPalette(root: HTMLElement) {
  const colours = activePalette?.[root.dataset.theme === "light" ? "light" : "dark"] ?? {};
  for (const token of TOKENS) {
    if (colours[token]) root.style.setProperty(`--${token}`, colours[token]!);
    else root.style.removeProperty(`--${token}`);
  }
}

function storedTheme(): Theme {
  const value = readLocal(KEY);
  return value === "light" || value === "dark" || value === "system" ? value : "system";
}

function apply(theme: Theme) {
  if (!hasBrowser()) return;
  const root = document.documentElement;
  root.classList.add("theme-switching");
  root.dataset.theme = resolve(theme);
  paintPalette(root);
  const canvas = getComputedStyle(root).getPropertyValue("--canvas").trim().split(/\s+/).join(", ");
  if (canvas) {
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", `rgb(${canvas})`);
  }
  window.setTimeout(() => root.classList.remove("theme-switching"), 200);
}

export const chosenPalette = (): Palette | null => activePalette;

export function choosePalette(next: Palette | null): void {
  activePalette = next;
  writeLocal(PALETTE_KEY, next ? JSON.stringify(next) : null);
  apply(storedTheme());
  for (const watcher of [...paletteWatchers]) watcher();
}

export function usePalette(): Palette | null {
  return useSyncExternalStore(
    (watcher) => {
      paletteWatchers.add(watcher);
      return () => void paletteWatchers.delete(watcher);
    },
    chosenPalette,
  );
}

export function useTheme() {
  const [theme, setTheme] = useState<Theme>(storedTheme);

  useEffect(() => {
    apply(theme);
    writeLocal(KEY, theme);
    if (theme !== "system") return;
    const mq = media();
    const onChange = () => apply("system");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [theme]);

  return { theme, setTheme, resolved: resolve(theme) };
}

export function useResolvedTheme(): "light" | "dark" {
  const [resolved, setResolved] = useState<"light" | "dark">(() =>
    hasBrowser() && document.documentElement.dataset.theme === "light" ? "light" : "dark",
  );
  useEffect(() => {
    if (!hasBrowser()) return;
    const root = document.documentElement;
    const read = () => setResolved(root.dataset.theme === "light" ? "light" : "dark");
    const observer = new MutationObserver(read);
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    read();
    return () => observer.disconnect();
  }, []);
  return resolved;
}
