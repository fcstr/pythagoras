import { useEffect, useState } from "react";
import { LuCheck, LuRefreshCw } from "react-icons/lu";
import { api, type MediaConfig } from "../api";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const primaryCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";

export function MediaSettingsPanel({ onError }: { onError: (msg: string) => void }) {
  const [cfg, setCfg] = useState<MediaConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  // Image fields
  const [imgEnabled, setImgEnabled] = useState(false);
  const [imgUrl, setImgUrl] = useState("");
  const [imgKey, setImgKey] = useState("");
  const [clearImgKey, setClearImgKey] = useState(false);
  const [imgModel, setImgModel] = useState("");
  const [imgSize, setImgSize] = useState("1024x1024");
  const [imgFmt, setImgFmt] = useState<"png" | "jpeg" | "webp">("png");
  const [imgComp, setImgComp] = useState("85");
  const [imgSdCpp, setImgSdCpp] = useState(false);
  const [imgTimeout, setImgTimeout] = useState("300");
  const [editUrl, setEditUrl] = useState("");
  const [editKey, setEditKey] = useState("");
  const [clearEditKey, setClearEditKey] = useState(false);
  const [editModel, setEditModel] = useState("");

  // Video fields
  const [vidEnabled, setVidEnabled] = useState(false);
  const [vidUrl, setVidUrl] = useState("");
  const [vidKey, setVidKey] = useState("");
  const [clearVidKey, setClearVidKey] = useState(false);
  const [vidModel, setVidModel] = useState("");
  const [vidSize, setVidSize] = useState("832x480");
  const [vidFrames, setVidFrames] = useState("49");
  const [vidFps, setVidFps] = useState("16");
  const [vidTimeout, setVidTimeout] = useState("1800");

  const hydrate = (c: MediaConfig) => {
    setCfg(c);
    setImgEnabled(c.image.enabled);
    setImgUrl(c.image.baseUrl);
    setImgKey("");
    setClearImgKey(false);
    setImgModel(c.image.model);
    setImgSize(c.image.defaultSize);
    setImgFmt(c.image.outputFormat);
    setImgComp(String(c.image.compression));
    setImgSdCpp(c.image.sdCppExtra);
    setImgTimeout(String(c.image.timeoutSeconds));
    setEditUrl(c.image.editBaseUrl);
    setEditKey("");
    setClearEditKey(false);
    setEditModel(c.image.editModel);

    setVidEnabled(c.video.enabled);
    setVidUrl(c.video.baseUrl);
    setVidKey("");
    setClearVidKey(false);
    setVidModel(c.video.model);
    setVidSize(c.video.defaultSize);
    setVidFrames(String(c.video.defaultFrames));
    setVidFps(String(c.video.defaultFps));
    setVidTimeout(String(c.video.timeoutSeconds));
  };

  useEffect(() => {
    api
      .mediaConfig()
      .then(hydrate)
      .catch((e) => onError((e as Error).message));
  }, [onError]);

  if (!cfg) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading media settings…
      </p>
    );
  }

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    try {
      const next = await api.saveMediaConfig({
        image: {
          enabled: imgEnabled,
          baseUrl: imgUrl,
          ...(imgKey ? { apiKey: imgKey } : clearImgKey ? { apiKey: null } : {}),
          model: imgModel,
          defaultSize: imgSize,
          outputFormat: imgFmt,
          compression: Number(imgComp) || 85,
          sdCppExtra: imgSdCpp,
          timeoutSeconds: Number(imgTimeout) || 300,
          editBaseUrl: editUrl,
          ...(editKey ? { editApiKey: editKey } : clearEditKey ? { editApiKey: null } : {}),
          editModel,
        },
        video: {
          enabled: vidEnabled,
          baseUrl: vidUrl,
          ...(vidKey ? { apiKey: vidKey } : clearVidKey ? { apiKey: null } : {}),
          model: vidModel,
          defaultSize: vidSize,
          defaultFrames: Number(vidFrames) || 49,
          defaultFps: Number(vidFps) || 16,
          timeoutSeconds: Number(vidTimeout) || 1800,
        },
      });
      hydrate(next);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={save} className="space-y-6">
      <section className="space-y-3 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-fg">Image generation & editing</h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              OpenAI-compatible <code className="font-mono">/v1/images/generations</code> &amp;{" "}
              <code className="font-mono">/v1/images/edits</code> (OpenAI, stable-diffusion.cpp,
              LocalAI, LiteLLM) or Google Gemini API (<code className="font-mono">generativelanguage.googleapis.com</code>).
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={imgEnabled}
            aria-label="Enable image generation"
            onClick={() => setImgEnabled((v) => !v)}
            className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition ${
              imgEnabled ? "bg-accent" : "bg-raised ring-1 ring-inset ring-line"
            }`}
          >
            <span
              className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
                imgEnabled ? "left-[1.125rem]" : "left-0.5"
              }`}
            />
          </button>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block sm:col-span-2">
            <span className="text-xs text-fg-muted">Endpoint base URL</span>
            <input
              value={imgUrl}
              onChange={(e) => setImgUrl(e.target.value)}
              placeholder="https://api.openai.com  or  http://127.0.0.1:8081"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">
              API key {cfg.image.hasApiKey ? "(stored — leave blank to keep)" : "(optional for local)"}
            </span>
            <input
              type="password"
              value={imgKey}
              onChange={(e) => {
                setImgKey(e.target.value);
                if (e.target.value) setClearImgKey(false);
              }}
              placeholder={cfg.image.hasApiKey ? "••••••••" : "Optional"}
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Model</span>
            <input
              value={imgModel}
              onChange={(e) => setImgModel(e.target.value)}
              placeholder="gpt-image-1 / flux / gemini-2.5-flash-image-preview"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Default size</span>
            <input
              value={imgSize}
              onChange={(e) => setImgSize(e.target.value)}
              placeholder="1024x1024"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label className="block">
              <span className="text-xs text-fg-muted">Format</span>
              <select
                value={imgFmt}
                onChange={(e) => setImgFmt(e.target.value as "png" | "jpeg" | "webp")}
                className={`${inputCls} mt-1 text-xs`}
              >
                <option value="png" className="bg-surface text-fg">PNG</option>
                <option value="jpeg" className="bg-surface text-fg">JPEG</option>
                <option value="webp" className="bg-surface text-fg">WebP</option>
              </select>
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">Timeout (s)</span>
              <input
                type="number"
                min={30}
                max={3600}
                value={imgTimeout}
                onChange={(e) => setImgTimeout(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
          </div>
          {imgFmt !== "png" && (
            <label className="block">
              <span className="text-xs text-fg-muted">Compression (0–100)</span>
              <input
                type="number"
                min={0}
                max={100}
                value={imgComp}
                onChange={(e) => setImgComp(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
          )}
        </div>

        <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-muted">
          <input
            type="checkbox"
            className="accent-accent"
            checked={imgSdCpp}
            onChange={(e) => setImgSdCpp(e.target.checked)}
          />
          <span>
            Enable <code className="font-mono">stable-diffusion.cpp</code> extra args (seed, steps,
            negative prompt, edit strength)
          </span>
        </label>

        {cfg.image.hasApiKey && !imgKey && (
          <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-faint">
            <input
              type="checkbox"
              className="accent-accent"
              checked={clearImgKey}
              onChange={(e) => setClearImgKey(e.target.checked)}
            />
            Clear stored image API key
          </label>
        )}

        <details className="pt-1 text-xs">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">
            Optional separate image-editing endpoint
          </summary>
          <div className="mt-2.5 grid gap-3 sm:grid-cols-2">
            <label className="block sm:col-span-2">
              <span className="text-xs text-fg-muted">Edit base URL (blank = reuse image endpoint)</span>
              <input
                value={editUrl}
                onChange={(e) => setEditUrl(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">Edit model</span>
              <input
                value={editModel}
                onChange={(e) => setEditModel(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">
                Edit API key {cfg.image.hasEditApiKey ? "(stored)" : ""}
              </span>
              <input
                type="password"
                value={editKey}
                onChange={(e) => {
                  setEditKey(e.target.value);
                  if (e.target.value) setClearEditKey(false);
                }}
                placeholder={cfg.image.hasEditApiKey ? "••••••••" : "Inherit"}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            {cfg.image.hasEditApiKey && !editKey && (
              <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-faint sm:col-span-2">
                <input
                  type="checkbox"
                  className="accent-accent"
                  checked={clearEditKey}
                  onChange={(e) => setClearEditKey(e.target.checked)}
                />
                Clear stored edit API key
              </label>
            )}
          </div>
        </details>
      </section>

      <section className="space-y-3 rounded-xl border border-line bg-raised/40 p-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-fg">Video generation</h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              OpenAI-compatible / <code className="font-mono">stable-diffusion.cpp</code>{" "}
              <code className="font-mono">/v1/videos/generations</code> endpoint (text-to-video and
              image-to-video).
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={vidEnabled}
            aria-label="Enable video generation"
            onClick={() => setVidEnabled((v) => !v)}
            className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition ${
              vidEnabled ? "bg-accent" : "bg-raised ring-1 ring-inset ring-line"
            }`}
          >
            <span
              className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${
                vidEnabled ? "left-[1.125rem]" : "left-0.5"
              }`}
            />
          </button>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block sm:col-span-2">
            <span className="text-xs text-fg-muted">Video endpoint base URL</span>
            <input
              value={vidUrl}
              onChange={(e) => setVidUrl(e.target.value)}
              placeholder="http://127.0.0.1:8082"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">
              API key {cfg.video.hasApiKey ? "(stored — leave blank to keep)" : "(optional)"}
            </span>
            <input
              type="password"
              value={vidKey}
              onChange={(e) => {
                setVidKey(e.target.value);
                if (e.target.value) setClearVidKey(false);
              }}
              placeholder={cfg.video.hasApiKey ? "••••••••" : "Optional"}
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Model</span>
            <input
              value={vidModel}
              onChange={(e) => setVidModel(e.target.value)}
              placeholder="wan2.1 / ltx-video"
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Default size</span>
            <input
              value={vidSize}
              onChange={(e) => setVidSize(e.target.value)}
              className={`${inputCls} mt-1 font-mono text-xs`}
            />
          </label>
          <div className="grid grid-cols-3 gap-2">
            <label className="block">
              <span className="text-xs text-fg-muted">Frames</span>
              <input
                type="number"
                min={1}
                max={1000}
                value={vidFrames}
                onChange={(e) => setVidFrames(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">FPS</span>
              <input
                type="number"
                min={1}
                max={120}
                value={vidFps}
                onChange={(e) => setVidFps(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs text-fg-muted">Timeout (s)</span>
              <input
                type="number"
                min={30}
                max={14400}
                value={vidTimeout}
                onChange={(e) => setVidTimeout(e.target.value)}
                className={`${inputCls} mt-1 font-mono text-xs`}
              />
            </label>
          </div>
        </div>

        {cfg.video.hasApiKey && !vidKey && (
          <label className="flex cursor-pointer items-center gap-2 text-xs text-fg-faint">
            <input
              type="checkbox"
              className="accent-accent"
              checked={clearVidKey}
              onChange={(e) => setClearVidKey(e.target.checked)}
            />
            Clear stored video API key
          </label>
        )}
      </section>

      <div className="flex items-center gap-3">
        <button type="submit" disabled={saving} className={primaryCls}>
          {saving ? (
            <>
              <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Saving…
            </>
          ) : saved ? (
            <>
              <LuCheck className="h-3.5 w-3.5" /> Saved
            </>
          ) : (
            "Save media settings"
          )}
        </button>
      </div>
    </form>
  );
}
