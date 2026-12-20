// Keeps the app's screens, font and clippings on the phone, so it opens at once even on a weak network.
const SHELL = "shell-v2", MEDIA = "media";
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(["/app", "/font-hi.woff2", "/font-en.woff2"])).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(k.filter((n) => n !== SHELL && n !== MEDIA).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});
async function refresh(cache, req, key) {
  const r = await fetch(req);
  if (r.ok) await cache.put(key, r.clone());
  return r;
}
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname === "/app") {
    // Show the saved screen now, fetch a newer one for next time.
    e.respondWith((async () => {
      const c = await caches.open(SHELL), old = await c.match("/app"), fresh = refresh(c, "/app", "/app");
      if (!old) return fresh;
      e.waitUntil(fresh.catch(() => {}));
      return old;
    })());
  } else if (u.pathname.startsWith("/font-") || u.pathname.startsWith("/media/")) {
    e.respondWith((async () => {
      const c = await caches.open(u.pathname.startsWith("/media/") ? MEDIA : SHELL);
      return (await c.match(u.pathname)) || refresh(c, e.request, u.pathname);
    })());
  }
});
