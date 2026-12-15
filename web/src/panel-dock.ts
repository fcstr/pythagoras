/**
 * Multi-side dockable & floating workspace panel geometry.
 *
 * Every side panel beside a chat (Browser, Terminal, Files, Git, Subagents,
 * Kanban) can be docked at `right`, `left`, `bottom`, or floated in a moveable
 * window (`float`). Preferences persist in localStorage per browser.
 */

export type Dock = "right" | "left" | "bottom" | "float";

const DOCKS: Dock[] = ["right", "left", "bottom", "float"];
const DOCKS_IN_ORDER: Dock[] = ["left", "right", "bottom", "float"];

export const isDock = (value: unknown): value is Dock => DOCKS.includes(value as Dock);
export const across = (dock: Dock): boolean => dock === "bottom";

export const KEEP = { w: 320, h: 260 };
export const DOCKED_MIN = { w: 300, h: 160 };
export const SPLIT = 0.55;
export const SPLIT_LEAST = 0.15;
export const EDGE = 4;

export function dockedSize(
  want: { width: number; height: number },
  area: { w: number; h: number },
): { width: number; height: number } {
  return {
    width: Math.round(Math.max(DOCKED_MIN.w, Math.min(want.width, area.w - KEEP.w))),
    height: Math.round(Math.max(DOCKED_MIN.h, Math.min(want.height, area.h - KEEP.h))),
  };
}

export type Frame = { x: number; y: number; w: number; h: number };
export type Places = Partial<Record<string, Dock>>;
export type Size = { width: number; height: number };
export type PlaceSizes = {
  left?: number;
  right?: number;
  bottom?: number;
  lead?: "left" | "right";
};
export type Frames = Partial<Record<string, Frame>>;

const FRAME_MIN = { w: 320, h: 200 };
const MARGIN = 16;
const SPREAD = 32;

function readObject(raw: string | null | undefined): Record<string, unknown> | null {
  if (!raw) return null;
  try {
    const stored = JSON.parse(raw) as unknown;
    return stored && typeof stored === "object" && !Array.isArray(stored)
      ? (stored as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

const isNumber = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n);

function toFrame(value: unknown): Frame | null {
  const f = value as Partial<Frame> | null;
  return f && typeof f === "object" && [f.x, f.y, f.w, f.h].every(isNumber)
    ? { x: f.x!, y: f.y!, w: f.w!, h: f.h! }
    : null;
}

export const readFrame = (raw: string | null | undefined): Frame | null =>
  toFrame(readObject(raw));

const clamp = (value: number, least: number, most: number) => Math.min(most, Math.max(least, value));

export function fitFrame(frame: Frame | null, area: { w: number; h: number }): Frame {
  const want = frame ?? { w: 520, h: 520, x: Infinity, y: MARGIN };
  const w = clamp(want.w, Math.min(FRAME_MIN.w, area.w), area.w);
  const least = Math.min(FRAME_MIN.h, area.h);
  const most = frame
    ? area.h
    : Math.min(Math.max(least, area.h - KEEP.h - MARGIN), Math.max(0, area.h - 2 * MARGIN));
  const h = clamp(want.h, least, most);
  const x = clamp(frame ? want.x : area.w - w - MARGIN, 0, Math.max(0, area.w - w));
  const y = clamp(want.y, 0, Math.max(0, area.h - h));
  return { x, y, w, h };
}

export function dropTarget(at: { x: number; y: number }, area: { w: number; h: number }): Dock {
  const edgeX = Math.min(96, area.w / 6);
  const edgeY = Math.min(96, area.h / 6);
  if (at.x <= edgeX) return "left";
  if (at.x >= area.w - edgeX) return "right";
  if (at.y >= area.h - edgeY) return "bottom";
  return "float";
}

export function readPlaces(raw: string | null | undefined): Places {
  return Object.fromEntries(
    Object.entries(readObject(raw) ?? {}).filter(([, place]) => isDock(place)),
  ) as Places;
}

export function readPlaceSizes(raw: string | null | undefined): PlaceSizes {
  const stored = readObject(raw) ?? {};
  const sizes: PlaceSizes = {};
  for (const place of ["left", "right", "bottom"] as const) {
    const n = stored[place];
    if (isNumber(n) && (place === "bottom" ? n >= DOCKED_MIN.h : n > 0)) sizes[place] = n;
  }
  if (stored.lead === "left" || stored.lead === "right") sizes.lead = stored.lead;
  return sizes;
}

export function readFrames(raw: string | null | undefined): Frames {
  const frames: Frames = {};
  for (const [kind, value] of Object.entries(readObject(raw) ?? {})) {
    const f = toFrame(value);
    if (f) frames[kind] = f;
  }
  return frames;
}

export function groupPanels<K extends string>(
  kinds: readonly K[],
  placeOf: (kind: K) => Dock,
): { place: Dock; kinds: K[] }[] {
  return DOCKS_IN_ORDER.map((place) => ({
    place,
    kinds: kinds.filter((k) => placeOf(k) === place),
  })).filter((g) => g.kinds.length > 0);
}

export function fitSides(
  left: number,
  right: number,
  w: number,
  lead?: "left" | "right",
): { left: number; right: number } {
  const room = Math.max(0, w - KEEP.w - (left ? EDGE : 0) - (right ? EDGE : 0));
  if (left + right <= room) return { left, right };
  if (lead && left && right) {
    const other = lead === "left" ? right : left;
    const given = Math.max(
      Math.min(DOCKED_MIN.w, other, room),
      room - (lead === "left" ? left : right),
    );
    return lead === "left"
      ? { left: room - given, right: given }
      : { left: given, right: room - given };
  }
  const scale = left + right > 0 ? room / (left + right) : 0;
  return { left: left * scale, right: right * scale };
}

export function spreadFrames(frames: readonly Frame[], area: { w: number; h: number }): Frame[] {
  const out: Frame[] = [];
  for (const f of frames) {
    let g = f;
    const covers = () => out.some((o) => Math.abs(o.x - g.x) < 1 && Math.abs(o.y - g.y) < 1);
    for (let step = 1; covers() && step <= frames.length + 1; step++) {
      g = fitFrame({ ...f, x: f.x - SPREAD * step, y: f.y + SPREAD * step }, area);
      if (covers()) g = fitFrame({ ...f, x: f.x + SPREAD * step, y: f.y - SPREAD * step }, area);
    }
    out.push(g);
  }
  return out;
}
