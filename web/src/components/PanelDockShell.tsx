import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  LuMaximize2,
  LuPanelBottom,
  LuPanelLeft,
  LuPanelRight,
  LuPictureInPicture2,
  LuX,
} from "react-icons/lu";
import {
  DOCKED_MIN,
  fitFrame,
  fitSides,
  groupPanels,
  readFrames,
  readPlaceSizes,
  readPlaces,
  spreadFrames,
  type Dock,
  type Frame,
  type Frames,
  type PlaceSizes,
  type Places,
} from "../panel-dock";

export interface DockablePanel {
  id: string;
  label: string;
  subtitle?: string;
  /** Optional extra button(s) rendered in the dock chrome (e.g. Fullscreen). */
  extraActions?: ReactNode;
  onClose: () => void;
  closeLabel?: string;
  closeDisabled?: boolean;
  content: ReactNode;
}

const PLACES_KEY = "pythagoras.panelPlaces";
const SIZES_KEY = "pythagoras.panelSizes";
const FRAMES_KEY = "pythagoras.panelFrames";

const DOCK_BUTTONS: { dock: Dock; label: string; icon: typeof LuPanelRight }[] = [
  { dock: "left", label: "Dock left", icon: LuPanelLeft },
  { dock: "bottom", label: "Dock bottom", icon: LuPanelBottom },
  { dock: "right", label: "Dock right", icon: LuPanelRight },
  { dock: "float", label: "Float window", icon: LuPictureInPicture2 },
];

function safeGet(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // ignore storage quota / private mode
  }
}

function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(max-width: 767px)").matches : false,
  );
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 767px)");
    const onChange = () => setMobile(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return mobile;
}

function DockBar({
  panel,
  dock,
  onDock,
  onDragStart,
}: {
  panel: DockablePanel;
  dock: Dock;
  onDock: (next: Dock) => void;
  onDragStart?: (e: React.PointerEvent) => void;
}) {
  return (
    <div
      onPointerDown={onDragStart}
      className={`flex shrink-0 items-center gap-1.5 border-b border-line bg-surface/95 px-2.5 py-1 text-[11px] ${
        dock === "float" ? "cursor-grab active:cursor-grabbing select-none" : ""
      }`}
    >
      <span className="font-medium text-fg-muted">{panel.label}</span>
      {panel.subtitle && (
        <span className="min-w-0 flex-1 truncate font-mono text-[10px] text-fg-faint">
          {panel.subtitle}
        </span>
      )}
      {!panel.subtitle && <span className="flex-1" />}
      {panel.extraActions}
      <div
        className="flex items-center gap-0.5 rounded-md bg-raised/60 p-0.5"
        onPointerDown={(e) => e.stopPropagation()}
      >
        {DOCK_BUTTONS.map(({ dock: d, label, icon: Icon }) => (
          <button
            key={d}
            type="button"
            onClick={() => onDock(d)}
            title={label}
            aria-label={`${panel.label}: ${label}`}
            className={`rounded p-1 transition ${
              dock === d
                ? "bg-surface text-accent shadow-sm"
                : "text-fg-faint hover:text-fg-muted"
            }`}
          >
            <Icon className="h-3 w-3" />
          </button>
        ))}
      </div>
      <button
        type="button"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={panel.onClose}
        disabled={panel.closeDisabled}
        title={panel.closeLabel ?? `Close ${panel.label}`}
        aria-label={panel.closeLabel ?? `Close ${panel.label}`}
        className="rounded p-1 text-fg-faint transition hover:bg-fg/10 hover:text-fg disabled:pointer-events-none disabled:opacity-35"
      >
        <LuX className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

/**
 * Wraps the chat conversation (`children`) together with any open panels,
 * supporting left / right / bottom docks and moveable floating windows on
 * desktop, plus a clean full-screen slide-over sheet on mobile viewports.
 */
export function PanelDockShell({
  panels,
  hidden = false,
  children,
}: {
  panels: DockablePanel[];
  hidden?: boolean;
  children: ReactNode;
}) {
  const isMobile = useIsMobile();
  const containerRef = useRef<HTMLDivElement>(null);
  const [area, setArea] = useState({ w: 1200, h: 720 });
  const [places, setPlaces] = useState<Places>(() => readPlaces(safeGet(PLACES_KEY)));
  const [sizes, setSizes] = useState<PlaceSizes>(() => {
    const stored = readPlaceSizes(safeGet(SIZES_KEY));
    // Preserve legacy right-side width if previously dragged before multi-dock existed.
    if (stored.right === undefined) {
      const legacy = Number(safeGet("panelWidth"));
      if (Number.isFinite(legacy) && legacy >= DOCKED_MIN.w) stored.right = legacy;
    }
    return stored;
  });
  const [frames, setFrames] = useState<Frames>(() => readFrames(safeGet(FRAMES_KEY)));
  const [zOrder, setZOrder] = useState<string[]>([]);
  const [mobileTab, setMobileTab] = useState<string | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) setArea({ w: r.width, h: r.height });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => safeSet(PLACES_KEY, JSON.stringify(places)), [places]);
  useEffect(() => safeSet(SIZES_KEY, JSON.stringify(sizes)), [sizes]);
  useEffect(() => safeSet(FRAMES_KEY, JSON.stringify(frames)), [frames]);

  // Keep mobile active tab pointed at a valid open panel.
  useEffect(() => {
    if (!panels.length) {
      setMobileTab(null);
    } else if (!mobileTab || !panels.some((p) => p.id === mobileTab)) {
      setMobileTab(panels[panels.length - 1].id);
    }
  }, [panels, mobileTab]);

  const placeOf = (id: string): Dock => places[id] ?? "right";

  const setDock = (id: string, next: Dock) => {
    setPlaces((prev) => ({ ...prev, [id]: next }));
    if (next === "float") {
      setZOrder((z) => [...z.filter((x) => x !== id), id]);
    }
  };

  const bringToFront = (id: string) => {
    setZOrder((z) => (z[z.length - 1] === id ? z : [...z.filter((x) => x !== id), id]));
  };

  const panelById = new Map(panels.map((p) => [p.id, p]));
  const grouped = groupPanels(
    panels.map((p) => p.id),
    placeOf,
  );
  const leftIds = grouped.find((g) => g.place === "left")?.kinds ?? [];
  const rightIds = grouped.find((g) => g.place === "right")?.kinds ?? [];
  const bottomIds = grouped.find((g) => g.place === "bottom")?.kinds ?? [];
  const floatIds = grouped.find((g) => g.place === "float")?.kinds ?? [];

  const wantLeft = leftIds.length ? (sizes.left ?? 460) : 0;
  const wantRight = rightIds.length ? (sizes.right ?? 520) : 0;
  const fittedSides = fitSides(wantLeft, wantRight, area.w, sizes.lead);
  const bottomHeight = bottomIds.length
    ? Math.max(DOCKED_MIN.h, Math.min(sizes.bottom ?? 300, Math.max(DOCKED_MIN.h, area.h - 240)))
    : 0;

  const dragSide = (side: "left" | "right") => (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startW = side === "left" ? fittedSides.left : fittedSides.right;
    const move = (ev: PointerEvent) => {
      const delta = side === "left" ? ev.clientX - startX : startX - ev.clientX;
      const nextW = Math.round(Math.max(DOCKED_MIN.w, Math.min(startW + delta, area.w - 320)));
      setSizes((prev) => ({ ...prev, [side]: nextW, lead: side }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const dragBottom = (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const startY = e.clientY;
    const startH = bottomHeight;
    const move = (ev: PointerEvent) => {
      const nextH = Math.round(
        Math.max(DOCKED_MIN.h, Math.min(startH + (startY - ev.clientY), area.h - 240)),
      );
      setSizes((prev) => ({ ...prev, bottom: nextH }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  // Compute non-overlapping frames for floating windows.
  const rawFloatFrames = floatIds.map((id) => fitFrame(frames[id] ?? null, area));
  const spreadFloatFrames = spreadFrames(rawFloatFrames, area);

  const startMoveFloat = (id: string, current: Frame) => (e: React.PointerEvent) => {
    bringToFront(id);
    e.currentTarget.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const move = (ev: PointerEvent) => {
      const next = fitFrame(
        {
          ...current,
          x: current.x + (ev.clientX - startX),
          y: current.y + (ev.clientY - startY),
        },
        area,
      );
      setFrames((prev) => ({ ...prev, [id]: next }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const startResizeFloat = (id: string, current: Frame) => (e: React.PointerEvent) => {
    e.stopPropagation();
    bringToFront(id);
    e.currentTarget.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const move = (ev: PointerEvent) => {
      const next = fitFrame(
        {
          ...current,
          w: current.w + (ev.clientX - startX),
          h: current.h + (ev.clientY - startY),
        },
        area,
      );
      setFrames((prev) => ({ ...prev, [id]: next }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const renderDockStack = (ids: string[], dock: "left" | "right" | "bottom") => {
    const horizontal = dock === "bottom";
    return (
      <div className={`flex min-h-0 flex-1 ${horizontal ? "flex-row" : "flex-col"}`}>
        {ids.map((id, idx) => {
          const p = panelById.get(id);
          if (!p) return null;
          return (
            <div
              key={id}
              className={`flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden ${
                idx > 0 ? (horizontal ? "border-l border-line" : "border-t border-line") : ""
              }`}
            >
              <DockBar panel={p} dock={dock} onDock={(d) => setDock(id, d)} />
              <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{p.content}</div>
            </div>
          );
        })}
      </div>
    );
  };

  const activeMobilePanel = panels.find((p) => p.id === mobileTab) ?? panels[0] ?? null;

  return (
    <div ref={containerRef} className={hidden ? "hidden" : "relative flex min-h-0 flex-1 overflow-hidden"}>
      {/* Left dock (desktop only) */}
      {!isMobile && leftIds.length > 0 && (
        <>
          <aside
            style={{ width: fittedSides.left }}
            className="flex shrink-0 flex-col overflow-hidden border-r border-line bg-canvas"
          >
            {renderDockStack(leftIds, "left")}
          </aside>
          <div
            onPointerDown={dragSide("left")}
            title="Drag to resize left panel"
            className="w-1 shrink-0 cursor-col-resize bg-line transition hover:bg-accent/40"
          />
        </>
      )}

      {/* Center column: conversation + optional bottom dock */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">{children}</div>

        {!isMobile && bottomIds.length > 0 && (
          <>
            <div
              onPointerDown={dragBottom}
              title="Drag to resize bottom panel"
              className="h-1 shrink-0 cursor-row-resize bg-line transition hover:bg-accent/40"
            />
            <aside
              style={{ height: bottomHeight }}
              className="flex shrink-0 flex-col overflow-hidden border-t border-line bg-canvas"
            >
              {renderDockStack(bottomIds, "bottom")}
            </aside>
          </>
        )}
      </div>

      {/* Right dock (desktop only) */}
      {!isMobile && rightIds.length > 0 && (
        <>
          <div
            onPointerDown={dragSide("right")}
            title="Drag to resize right panel"
            className="w-1 shrink-0 cursor-col-resize bg-line transition hover:bg-accent/40"
          />
          <aside
            style={{ width: fittedSides.right }}
            className="flex shrink-0 flex-col overflow-hidden border-l border-line bg-canvas [&:fullscreen]:w-screen"
          >
            {renderDockStack(rightIds, "right")}
          </aside>
        </>
      )}

      {/* Floating panel windows (desktop only) */}
      {!isMobile &&
        floatIds.map((id, idx) => {
          const p = panelById.get(id);
          if (!p) return null;
          const f = spreadFloatFrames[idx];
          const zIdx = 30 + Math.max(0, zOrder.indexOf(id));
          return (
            <div
              key={id}
              onPointerDown={() => bringToFront(id)}
              style={{
                left: f.x,
                top: f.y,
                width: f.w,
                height: f.h,
                zIndex: zIdx,
              }}
              className="absolute flex flex-col overflow-hidden rounded-xl border border-line bg-canvas shadow-pop"
            >
              <DockBar
                panel={p}
                dock="float"
                onDock={(d) => setDock(id, d)}
                onDragStart={startMoveFloat(id, f)}
              />
              <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{p.content}</div>
              <div
                onPointerDown={startResizeFloat(id, f)}
                title="Drag to resize floating panel"
                className="absolute bottom-0 right-0 grid h-4 w-4 cursor-nwse-resize place-items-center text-fg-faint hover:text-accent"
              >
                <LuMaximize2 className="h-2.5 w-2.5 rotate-90" />
              </div>
            </div>
          );
        })}

      {/* Mobile slide-over sheet for any open panels */}
      {isMobile && activeMobilePanel && (
        <div className="absolute inset-0 z-40 flex flex-col bg-canvas">
          <div className="flex shrink-0 items-center gap-1 border-b border-line bg-surface px-2 py-1.5">
            <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
              {panels.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setMobileTab(p.id)}
                  className={`shrink-0 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                    p.id === activeMobilePanel.id
                      ? "bg-accent/12 text-accent"
                      : "text-fg-muted hover:bg-fg/5 hover:text-fg"
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={activeMobilePanel.onClose}
              disabled={activeMobilePanel.closeDisabled}
              aria-label={activeMobilePanel.closeLabel ?? `Close ${activeMobilePanel.label}`}
              className="shrink-0 rounded-lg px-2 py-1 text-xs text-fg-muted hover:bg-fg/10 hover:text-fg disabled:pointer-events-none disabled:opacity-35"
            >
              <LuX className="h-4 w-4" />
            </button>
          </div>
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {activeMobilePanel.content}
          </div>
        </div>
      )}
    </div>
  );
}
