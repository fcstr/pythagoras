import { useCallback, useEffect, useRef, useState } from "react";
import {
  LuDownload,
  LuFilm,
  LuImage,
  LuPencil,
  LuRefreshCw,
  LuSearch,
  LuSettings,
  LuSparkles,
  LuTrash2,
  LuUpload,
  LuX,
} from "react-icons/lu";
import { api, type MediaConfig, type MediaItem, type MediaJob } from "../api";
import { ConfirmDialog } from "./Modal";

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function MediaPage({ onOpenSettings }: { onOpenSettings: () => void }) {
  const [config, setConfig] = useState<MediaConfig | null>(null);
  const [items, setItems] = useState<MediaItem[]>([]);
  const [jobs, setJobs] = useState<MediaJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [mode, setMode] = useState<"image" | "edit" | "video">("image");
  const [prompt, setPrompt] = useState("");
  const [size, setSize] = useState("");
  const [seed, setSeed] = useState("");
  const [steps, setSteps] = useState("");
  const [negativePrompt, setNegativePrompt] = useState("");
  const [frames, setFrames] = useState("");
  const [fps, setFps] = useState("");
  const [strength, setStrength] = useState("0.75");
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const [filterKind, setFilterKind] = useState<"all" | "image" | "video">("all");
  const [query, setQuery] = useState("");
  const [lightbox, setLightbox] = useState<MediaItem | null>(null);
  const [pendingDelete, setPendingDelete] = useState<MediaItem | null>(null);
  const uploadRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const r = await api.media({
        kind: filterKind === "all" ? undefined : filterKind,
        q: query,
      });
      setConfig(r.config);
      setItems(r.items);
      setJobs(r.jobs);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [filterKind, query]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const es = new EventSource("/api/media/events");
    es.onmessage = () => {
      void load();
    };
    return () => es.close();
  }, [load]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const common = {
        prompt: prompt.trim(),
        ...(size.trim() ? { size: size.trim() } : {}),
        ...(seed.trim() ? { seed: Number(seed) } : {}),
        ...(steps.trim() ? { steps: Number(steps) } : {}),
        ...(negativePrompt.trim() ? { negativePrompt: negativePrompt.trim() } : {}),
      };
      if (mode === "image") {
        await api.generateImage(common);
      } else if (mode === "edit") {
        if (!sourceIds.length) {
          throw new Error("Pick at least one source image from the gallery or upload one.");
        }
        await api.editImage({
          ...common,
          sourceIds,
          ...(strength.trim() ? { strength: Number(strength) } : {}),
        });
      } else {
        await api.generateVideo({
          ...common,
          ...(frames.trim() ? { frames: Number(frames) } : {}),
          ...(fps.trim() ? { fps: Number(fps) } : {}),
          ...(sourceIds[0] ? { sourceId: sourceIds[0] } : {}),
          ...(strength.trim() && sourceIds[0] ? { strength: Number(strength) } : {}),
        });
      }
      setPrompt("");
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleUpload = async (file: File) => {
    setError(null);
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Failed to read file"));
        reader.readAsDataURL(file);
      });
      const res = await api.uploadMediaImage(dataUrl, file.name);
      await load();
      if (mode === "edit" || mode === "video") {
        setSourceIds((prev) =>
          mode === "video" ? [res.item.id] : [...prev.filter((id) => id !== res.item.id), res.item.id],
        );
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const readyForMode =
    mode === "image"
      ? config?.imageReady
      : mode === "edit"
        ? config?.editReady
        : config?.videoReady;

  const sourceItems = sourceIds
    .map((id) => items.find((it) => it.id === id))
    .filter((x): x is MediaItem => Boolean(x));

  return (
    <div className="h-full overflow-y-auto px-4 py-6">
      <div className="mx-auto w-full max-w-5xl space-y-5">
        <header className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-line bg-gradient-to-br from-accent/10 via-transparent to-transparent px-5 py-4">
          <div className="flex items-start gap-3">
            <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-accent/12 text-accent">
              <LuImage className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-fg">Media Studio</h2>
              <p className="mt-0.5 text-xs text-fg-muted">
                Generate and edit images or videos directly, and browse everything agents create in
                chats.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input
              ref={uploadRef}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void handleUpload(f);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              onClick={() => uploadRef.current?.click()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs text-fg-muted hover:text-fg"
            >
              <LuUpload className="h-3.5 w-3.5" /> Upload image
            </button>
            <button
              type="button"
              onClick={onOpenSettings}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs text-fg-muted hover:text-fg"
            >
              <LuSettings className="h-3.5 w-3.5" /> Endpoints
            </button>
          </div>
        </header>

        {error && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
            <span>{error}</span>
            <button type="button" onClick={() => setError(null)}>
              <LuX className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Studio creation composer */}
        <form
          onSubmit={submit}
          className="space-y-3 rounded-2xl border border-line bg-surface/60 p-4"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                ["image", "Generate image", LuSparkles],
                ["edit", "Edit image", LuPencil],
                ["video", "Generate video", LuFilm],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                type="button"
                onClick={() => setMode(id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  mode === id
                    ? "bg-accent/15 text-accent ring-1 ring-inset ring-accent/30"
                    : "bg-fg/5 text-fg-muted hover:bg-fg/10 hover:text-fg"
                }`}
              >
                <Icon className="h-3.5 w-3.5" /> {label}
              </button>
            ))}

            {config && !readyForMode && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="ml-auto text-xs text-warn hover:underline"
              >
                Configure {mode === "video" ? "video" : "image"} endpoint in Settings → Media
              </button>
            )}
          </div>

          {(mode === "edit" || mode === "video") && (
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-dashed border-line bg-raised/30 px-3 py-2 text-xs">
              <span className="text-fg-subtle">
                {mode === "edit" ? "Source image(s):" : "Optional starting frame:"}
              </span>
              {sourceItems.length === 0 ? (
                <span className="text-fg-faint">
                  Click &ldquo;{mode === "edit" ? "Edit" : "Animate"}&rdquo; on any gallery image
                  below, or upload one.
                </span>
              ) : (
                sourceItems.map((src) => (
                  <span
                    key={src.id}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-2 py-1"
                  >
                    <img
                      src={src.url}
                      alt={src.title}
                      className="h-5 w-5 rounded object-cover"
                    />
                    <span className="max-w-[10rem] truncate text-fg">{src.title}</span>
                    <button
                      type="button"
                      onClick={() => setSourceIds((prev) => prev.filter((x) => x !== src.id))}
                      className="text-fg-faint hover:text-danger"
                    >
                      <LuX className="h-3 w-3" />
                    </button>
                  </span>
                ))
              )}
            </div>
          )}

          <textarea
            rows={2}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder={
              mode === "edit"
                ? "Describe what to change in the selected image…"
                : mode === "video"
                  ? "Describe the motion and scene for the video clip…"
                  : "Describe the image to generate…"
            }
            className="w-full resize-y rounded-xl border border-line bg-canvas px-3 py-2 text-sm text-fg outline-none placeholder:text-fg-faint focus:border-accent/60"
          />

          <div className="flex flex-wrap items-center gap-2">
            <input
              value={size}
              onChange={(e) => setSize(e.target.value)}
              placeholder={
                mode === "video"
                  ? config?.video.defaultSize || "832x480"
                  : config?.image.defaultSize || "1024x1024"
              }
              className="w-28 rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 font-mono text-xs text-fg outline-none"
              title="Size (WIDTHxHEIGHT)"
            />
            {mode === "video" && (
              <>
                <input
                  type="number"
                  value={frames}
                  onChange={(e) => setFrames(e.target.value)}
                  placeholder={`${config?.video.defaultFrames ?? 49} frames`}
                  className="w-24 rounded-lg border border-line bg-raised/60 px-2 py-1.5 font-mono text-xs text-fg outline-none"
                />
                <input
                  type="number"
                  value={fps}
                  onChange={(e) => setFps(e.target.value)}
                  placeholder={`${config?.video.defaultFps ?? 16} fps`}
                  className="w-20 rounded-lg border border-line bg-raised/60 px-2 py-1.5 font-mono text-xs text-fg outline-none"
                />
              </>
            )}
            {(mode === "edit" || (mode === "video" && sourceIds.length > 0)) && (
              <input
                type="number"
                step="0.05"
                min={0}
                max={1}
                value={strength}
                onChange={(e) => setStrength(e.target.value)}
                placeholder="strength"
                title="Strength (0..1)"
                className="w-24 rounded-lg border border-line bg-raised/60 px-2 py-1.5 font-mono text-xs text-fg outline-none"
              />
            )}
            <input
              type="number"
              value={seed}
              onChange={(e) => setSeed(e.target.value)}
              placeholder="Seed"
              className="w-24 rounded-lg border border-line bg-raised/60 px-2 py-1.5 font-mono text-xs text-fg outline-none"
            />
            <input
              type="number"
              value={steps}
              onChange={(e) => setSteps(e.target.value)}
              placeholder="Steps"
              className="w-20 rounded-lg border border-line bg-raised/60 px-2 py-1.5 font-mono text-xs text-fg outline-none"
            />
            <input
              value={negativePrompt}
              onChange={(e) => setNegativePrompt(e.target.value)}
              placeholder="Negative prompt (optional)"
              className="min-w-0 flex-1 basis-40 rounded-lg border border-line bg-raised/60 px-2.5 py-1.5 text-xs text-fg outline-none"
            />
            <button
              type="submit"
              disabled={submitting || !prompt.trim() || !readyForMode}
              className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
            >
              {submitting ? (
                <>
                  <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Starting…
                </>
              ) : (
                <>
                  <LuSparkles className="h-3.5 w-3.5" />
                  {mode === "edit" ? "Edit" : mode === "video" ? "Generate video" : "Generate"}
                </>
              )}
            </button>
          </div>
        </form>

        {/* Active / recent background jobs */}
        {jobs.length > 0 && (
          <div className="space-y-1.5">
            {jobs.map((j) => (
              <div
                key={j.id}
                className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs ${
                  j.status === "error"
                    ? "border-danger/35 bg-danger/10 text-danger"
                    : j.status === "done"
                      ? "border-ok/30 bg-ok/5 text-ok"
                      : "border-accent/35 bg-accent/10 text-accent"
                }`}
              >
                {j.status === "running" && <LuRefreshCw className="h-3.5 w-3.5 animate-spin" />}
                <span className="font-medium capitalize">{j.kind}</span>
                <span className="min-w-0 flex-1 truncate">{j.prompt}</span>
                <span>{j.status === "error" ? j.error : j.status}</span>
              </div>
            ))}
          </div>
        )}

        {/* Gallery filter bar */}
        <div className="flex flex-wrap items-center gap-2">
          {(["all", "image", "video"] as const).map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setFilterKind(k)}
              className={`rounded-lg px-2.5 py-1 text-xs capitalize transition ${
                filterKind === k
                  ? "bg-accent/12 text-accent ring-1 ring-inset ring-accent/25"
                  : "bg-fg/5 text-fg-muted hover:bg-fg/10"
              }`}
            >
              {k === "all" ? "All" : `${k}s`}
            </button>
          ))}
          <div className="relative ml-auto w-56">
            <LuSearch className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search gallery…"
              className="w-full rounded-lg border border-line bg-raised/60 py-1 pl-8 pr-2.5 text-xs text-fg outline-none placeholder:text-fg-faint focus:border-accent/60"
            />
          </div>
        </div>

        {/* Gallery grid */}
        {loading ? (
          <p className="flex items-center gap-2 py-8 text-sm text-fg-subtle">
            <LuRefreshCw className="h-4 w-4 animate-spin" /> Loading gallery…
          </p>
        ) : items.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-line px-4 py-12 text-center text-xs text-fg-faint">
            No media yet. Generate or upload images/videos above, or ask an agent to call{" "}
            <code className="font-mono">generate_image</code> /{" "}
            <code className="font-mono">generate_video</code>.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((item) => (
              <div
                key={item.id}
                className="group overflow-hidden rounded-xl border border-line bg-surface/60 transition hover:border-accent/40"
              >
                <div
                  onClick={() => setLightbox(item)}
                  className="relative aspect-video cursor-pointer overflow-hidden bg-canvas"
                >
                  {item.kind === "video" ? (
                    <video
                      src={item.url}
                      muted
                      playsInline
                      preload="metadata"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <img
                      src={item.url}
                      alt={item.title}
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  )}
                  <span className="absolute left-2 top-2 rounded bg-canvas/80 px-1.5 py-0.5 text-[10px] font-medium uppercase text-fg">
                    {item.kind}
                  </span>
                </div>
                <div className="p-2.5">
                  <p className="truncate text-xs font-medium text-fg" title={item.prompt || item.title}>
                    {item.title}
                  </p>
                  <p className="mt-0.5 truncate font-mono text-[10px] text-fg-faint">
                    {item.model ? `${item.model} · ` : ""}
                    {fmtSize(item.sizeBytes)}
                  </p>
                  <div className="mt-2 flex items-center gap-1">
                    {item.kind === "image" && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setMode("edit");
                            setSourceIds((prev) =>
                              prev.includes(item.id) ? prev : [...prev, item.id],
                            );
                          }}
                          className="rounded border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:text-fg"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setMode("video");
                            setSourceIds([item.id]);
                          }}
                          className="rounded border border-line px-2 py-0.5 text-[11px] text-fg-muted hover:text-fg"
                        >
                          Animate
                        </button>
                      </>
                    )}
                    <a
                      href={item.url}
                      download={item.filename}
                      title="Download"
                      className="ml-auto rounded p-1 text-fg-muted hover:bg-fg/10 hover:text-fg"
                    >
                      <LuDownload className="h-3.5 w-3.5" />
                    </a>
                    <button
                      type="button"
                      onClick={() => setPendingDelete(item)}
                      title="Delete"
                      className="rounded p-1 text-fg-faint hover:bg-danger/10 hover:text-danger"
                    >
                      <LuTrash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Lightbox modal */}
      {lightbox && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/85 p-4 backdrop-blur-sm"
          onMouseDown={(e) => e.target === e.currentTarget && setLightbox(null)}
        >
          <div className="max-h-[90vh] w-full max-w-4xl overflow-hidden rounded-2xl border border-line bg-surface shadow-pop">
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-fg">{lightbox.title}</p>
                {lightbox.prompt && (
                  <p className="truncate text-xs text-fg-muted">{lightbox.prompt}</p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <a
                  href={lightbox.url}
                  download={lightbox.filename}
                  className="inline-flex items-center gap-1 rounded-lg border border-line px-2.5 py-1 text-xs text-fg-muted hover:text-fg"
                >
                  <LuDownload className="h-3.5 w-3.5" /> Download
                </a>
                <button
                  type="button"
                  onClick={() => setLightbox(null)}
                  className="rounded-lg p-1 text-fg-subtle hover:bg-fg/10 hover:text-fg"
                >
                  <LuX className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="flex max-h-[75vh] items-center justify-center bg-canvas p-4">
              {lightbox.kind === "video" ? (
                <video
                  src={lightbox.url}
                  controls
                  autoPlay
                  className="max-h-[70vh] max-w-full rounded-lg"
                />
              ) : (
                <img
                  src={lightbox.url}
                  alt={lightbox.title}
                  className="max-h-[70vh] max-w-full rounded-lg object-contain"
                />
              )}
            </div>
          </div>
        </div>
      )}

      {pendingDelete && (
        <ConfirmDialog
          title={`Delete "${pendingDelete.title}"?`}
          message={`Permanently deletes ${pendingDelete.filename}.`}
          confirmLabel="Delete"
          onCancel={() => setPendingDelete(null)}
          onConfirm={async () => {
            const id = pendingDelete.id;
            setPendingDelete(null);
            try {
              await api.deleteMedia(id);
              if (lightbox?.id === id) setLightbox(null);
              setSourceIds((prev) => prev.filter((x) => x !== id));
              void load();
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        />
      )}
    </div>
  );
}
