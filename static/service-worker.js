/* SayWell Service Worker - Offline Caching for Core Assistive Communication */

const CACHE_NAME = "speakease-cache-v5";
const PRECACHE_URLS = [
  "/offline",
  "/board",
  "/emergency",
  "/pain-map",
  "/sos",
  "/static/css/style.css",
  "/static/js/app.js",
  "/static/js/speech.js",
  "/static/js/voice_input.js",
  "/static/js/offline.js",
  "/static/js/sos.js",
  "/static/audio/loud-sos-beep.wav",
  "/static/manifest.json",
  "/static/images/symbols/saywell-logo.svg",
  "/static/images/symbols/icon-192.svg",
  "/static/images/symbols/icon-512.svg",
  "/static/images/body_map/body-front.svg",
  "/static/images/body_map/body-back.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return Promise.allSettled(
        PRECACHE_URLS.map((url) =>
          cache.add(url).catch(() => null)
        )
      );
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never cache login/logout/connections mutations or private caregiver/SOS APIs
  if (
    url.pathname.startsWith("/api/caregiver") ||
    url.pathname.startsWith("/api/sos/") ||
    url.pathname === "/logout"
  ) {
    return;
  }

  // Static assets: cache-first
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.json") {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((resp) => {
          if (resp && resp.ok) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return resp;
        });
      })
    );
    return;
  }

  // Offline bundle API: network-first, fallback to cache
  if (url.pathname === "/api/offline-bundle") {
    event.respondWith(
      fetch(req)
        .then((resp) => {
          if (resp && resp.ok) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return resp;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // HTML navigation: network-first, fallback to cached page or /offline
  if (req.mode === "navigate" || (req.headers.get("accept") || "").includes("text/html")) {
    event.respondWith(
      fetch(req)
        .then((resp) => {
          if (resp && resp.ok && ["/board", "/emergency", "/pain-map", "/offline", "/sos"].includes(url.pathname)) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return resp;
        })
        .catch(async () => {
          const cached = await caches.match(req);
          if (cached) return cached;
          return caches.match("/offline");
        })
    );
  }
});

// Web Push Notifications support (when configured by server VAPID keys)
self.addEventListener("push", (event) => {
  let payload = {
    title: "SayWell SOS Emergency Alert",
    body: "An authorised patient has sent an emergency alert. Open SayWell immediately.",
    url: "/caregiver/dashboard"
  };
  try {
    if (event.data) {
      payload = Object.assign(payload, event.data.json());
    }
  } catch (_err) {
    if (event.data) payload.body = event.data.text();
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: "/static/images/symbols/icon-192.svg",
      badge: "/static/images/symbols/icon-192.svg",
      tag: payload.tag || "saywell-sos",
      requireInteraction: true,
      renotify: true,
      silent: false,
      vibrate: [500, 200, 500, 200, 500],
      actions: [{ action: "open", title: "Open & Acknowledge" }],
      data: { url: payload.url || "/caregiver/dashboard" }
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/caregiver/dashboard";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.includes(targetUrl) && "focus" in client) {
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return null;
    })
  );
});
