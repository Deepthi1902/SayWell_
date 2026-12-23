/* SayWell - Offline Caching, LocalStorage Sync & Status Indicator */

(function () {
  "use strict";

  const BUNDLE_KEY = "saywell_offline_bundle_v1";
  const SYNC_KEY = "saywell_offline_synced_at";

  const CORE_FALLBACK_PHRASES = [
    { label: "Water", spoken_text: "I need water, please." },
    { label: "Help", spoken_text: "I need help, please." },
    { label: "Pain", spoken_text: "I am in pain." },
    { label: "Call Family", spoken_text: "Please call my family." },
    { label: "Bathroom", spoken_text: "I need to use the bathroom, please." },
    { label: "Yes", spoken_text: "Yes." },
    { label: "No", spoken_text: "No." },
    { label: "Wait", spoken_text: "Please wait a moment." },
    { label: "Thank You", spoken_text: "Thank you for helping me." },
  ];

  const SayWellOffline = {
    getBundle() {
      try {
        const raw = localStorage.getItem(BUNDLE_KEY);
        if (raw) return JSON.parse(raw);
      } catch (_err) {
        // ignore
      }
      return {
        categories: [],
        vocabulary: CORE_FALLBACK_PHRASES.map((p, i) => ({
          id: -(i + 1),
          label: p.label,
          spoken_text: p.spoken_text,
          category_slug: "core",
          symbol_icon: "chat",
          is_emergency: p.label === "Help" || p.label === "Call Family" || p.label === "Pain" ? 1 : 0,
        })),
        emergency: CORE_FALLBACK_PHRASES.filter((p) =>
          ["Help", "Pain", "Call Family"].includes(p.label)
        ),
        saved_phrases: [],
      };
    },

    getLastSync() {
      try {
        return localStorage.getItem(SYNC_KEY) || "";
      } catch (_err) {
        return "";
      }
    },

    async syncBundle() {
      if (!navigator.onLine) return false;
      try {
        const resp = await fetch("/api/offline-bundle", { cache: "no-store" });
        if (!resp.ok) return false;
        const bundle = await resp.json();
        localStorage.setItem(BUNDLE_KEY, JSON.stringify(bundle));
        localStorage.setItem(SYNC_KEY, new Date().toLocaleString());
        if (bundle.settings && window.SayWell) {
          localStorage.setItem("saywell_settings", JSON.stringify(bundle.settings));
        }
        return true;
      } catch (_err) {
        return false;
      }
    },

    updateStatusUI() {
      const online = navigator.onLine;
      const pill = document.getElementById("conn-pill");
      const pillText = document.getElementById("conn-pill-text");
      const banner = document.getElementById("offline-banner");

      if (pill && pillText) {
        pill.classList.toggle("is-offline", !online);
        pillText.textContent = online ? "Online" : "Offline mode";
      }
      if (banner) {
        banner.hidden = online;
      }
    },

    registerServiceWorker() {
      if (!("serviceWorker" in navigator)) return;
      navigator.serviceWorker
        .register("/service-worker.js", { scope: "/" })
        .catch(() => {
          // Service worker registration failed silently on unsupported contexts
        });
    },
  };

  window.SayWellOffline = SayWellOffline;

  window.addEventListener("online", () => {
    SayWellOffline.updateStatusUI();
    SayWellOffline.syncBundle();
    if (window.SayWell) window.SayWell.toast("Back online. Syncing saved communication content.");
  });

  window.addEventListener("offline", () => {
    SayWellOffline.updateStatusUI();
    if (window.SayWell) window.SayWell.toast("You are offline. Saved core phrases and symbols remain available.");
  });

  document.addEventListener("DOMContentLoaded", () => {
    SayWellOffline.updateStatusUI();
    SayWellOffline.registerServiceWorker();
    SayWellOffline.syncBundle();
  });
})();
