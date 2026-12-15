/*
 * Pythagoras PWA service worker.
 *
 * Keeps the app shell and content-hashed Vite assets cached for instant startup
 * and clean offline fallback while NEVER caching `/api/*` or `/voice-assets/*`.
 * Navigation requests use network-first so live Pythagoras updates take effect
 * on the very next reload.
 */
const SHELL = "pythagoras-shell-v1";
const ASSETS = "pythagoras-assets-v1";
const USED = "pythagoras-assets-used-v1";
const CACHES = [SHELL, ASSETS, USED];
const FRESH_FIRST = ["/theme-init.js", "/manifest.webmanifest"];
const MAX_ASSETS = 200;

const noop = () => undefined;
const isHtml = (response) => (response.headers.get("content-type") || "").includes("text/html");
const isPage = (response) => response.ok && isHtml(response);
const isAsset = (response) => response.ok && !isHtml(response);
const assetsOf = (html) => [
  ...new Set(Array.from(html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g), (m) => m[1])),
];
const isShell = (html) => /<div id="root">/.test(html) && assetsOf(html).length > 0;
const keep = (event, work) => event.waitUntil(Promise.resolve(work).catch(noop));

const touched = new Set();
function touch(path) {
  if (touched.has(path)) return;
  touched.add(path);
  return caches
    .open(USED)
    .then((cache) =>
      cache.put(path, new Response(null, { headers: { "x-used": String(Date.now()) } }))
    );
}

async function saveAsset(path, response) {
  await (await caches.open(ASSETS)).put(path, response);
  touched.delete(path);
  await touch(path);
}

const loading = new Map();
function loadAsset(path) {
  if (!loading.has(path)) {
    const load = async () => {
      const stored = await caches.match(path, { cacheName: ASSETS });
      if (stored) {
        await touch(path)?.catch(noop);
        return stored;
      }
      const response = await fetch(path);
      if (isAsset(response)) await saveAsset(path, response.clone()).catch(noop);
      return response;
    };
    loading.set(path, load().finally(() => loading.delete(path)));
  }
  return loading.get(path).then((response) => response.clone());
}

async function prune() {
  const [shell, assets, used] = await Promise.all([
    caches.open(SHELL),
    caches.open(ASSETS),
    caches.open(USED),
  ]);
  const page = await shell.match("/");
  const needed = new Set(page ? assetsOf(await page.text()) : []);
  const ages = await Promise.all(
    (await assets.keys()).map(async (request) => {
      const path = new URL(request.url).pathname;
      const stamp = await used.match(path);
      return {
        path,
        at: needed.has(path) ? Infinity : Number(stamp?.headers.get("x-used")) || 0,
      };
    })
  );
  ages.sort((a, b) => b.at - a.at);
  await Promise.all(
    ages.slice(MAX_ASSETS).flatMap(({ path }) => [assets.delete(path), used.delete(path)])
  );
}

async function storeShell(response) {
  const html = await response.clone().text();
  if (!isShell(html)) throw new Error("not the portal page");
  const paths = assetsOf(html);
  await Promise.all(paths.map((path) => loadAsset(path).catch(noop)));
  const assets = await caches.open(ASSETS);
  const stored = await Promise.all(paths.map((path) => assets.match(path)));
  if (stored.some((copy) => !copy)) throw new Error("assets incomplete");
  const shell = await caches.open(SHELL);
  const before = await shell.match("/");
  const newBuild = !before || assetsOf(await before.text()).join() !== paths.join();
  await shell.put("/", response);
  if (newBuild) await prune();
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL)
      .then((cache) => cache.addAll([...FRESH_FIRST, "/logo-192.png", "/favicon-32.png"]))
      .then(() => fetch("/"))
      .then((response) => {
        if (!isPage(response)) throw new Error(`/ answered ${response.status}`);
        return storeShell(response);
      })
      .then(() => self.skipWaiting())
      .catch(noop)
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => !CACHES.includes(key)).map((key) => caches.delete(key)))
      )
      .then(() => prune().catch(noop))
      .then(() => self.clients.claim())
  );
});

function freshFirst(event, request, key, store) {
  const kept = () => caches.match(key, { cacheName: SHELL });
  return fetch(request).then(
    (response) => {
      if (response.status >= 500) return kept().then((copy) => copy || response);
      if (response.ok) keep(event, store(response.clone()));
      return response;
    },
    () => kept().then((copy) => copy || Response.error())
  );
}

const passThrough = (url) =>
  url.pathname.startsWith("/api/") ||
  url.pathname.startsWith("/voice-assets/") ||
  url.pathname.startsWith("/browser-ui/");

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || passThrough(url)) return;
  const path = url.pathname;

  if (request.mode === "navigate") {
    event.respondWith(
      freshFirst(event, request, "/", (response) => isPage(response) && storeShell(response))
    );
    return;
  }
  if (path.startsWith("/assets/")) {
    event.respondWith(loadAsset(path));
    return;
  }
  if (FRESH_FIRST.includes(path)) {
    event.respondWith(
      freshFirst(event, request, path, (response) =>
        caches.open(SHELL).then((cache) => cache.put(path, response))
      )
    );
    return;
  }
  if (path.endsWith(".png")) {
    const fresh = fetch(request);
    keep(
      event,
      fresh.then((response) => {
        if (!response.ok) return;
        const copy = response.clone();
        return caches.open(SHELL).then((cache) => cache.put(path, copy));
      })
    );
    event.respondWith(caches.match(path, { cacheName: SHELL }).then((stored) => stored || fresh));
  }
});
