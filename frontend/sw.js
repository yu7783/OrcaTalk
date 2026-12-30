const CACHE_NAME = "orcatalk-static-v3";
const STATIC_ASSETS = [
  "/",
  "/css/style.css",
  "/css/features/core.css",
  "/css/features/search.css",
  "/css/features/stats.css",
  "/css/features/speech.css",
  "/css/features/studio.css",
  "/css/features/stamps.css",
  "/js/core.js",
  "/js/sound.js",
  "/js/settings.js",
  "/js/world_store.js",
  "/js/features/search.js",
  "/js/features/charts.js",
  "/js/features/stats.js",
  "/js/features/speech.js",
  "/js/features/stamps.js",
  "/js/features/studio.js",
  "/js/features/backup.js",
  "/js/app.js",
  "/manifest.json",
  "/icons/icon.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.pathname.startsWith("/api") || url.pathname.startsWith("/ws")) {
    return;
  }
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        if (resp && resp.status === 200 && event.request.method === "GET") {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return resp;
      })
      .catch(() => caches.match(event.request))
  );
});
