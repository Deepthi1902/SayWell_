/* SayWell - Shared UI Helpers & Accessibility Controls */

(function () {
  "use strict";

  const SayWell = {
    getCsrfToken() {
      const meta = document.querySelector('meta[name="csrf-token"]');
      return meta ? meta.getAttribute("content") : "";
    },

    async postJson(url, payload) {
      const resp = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": this.getCsrfToken(),
        },
        body: JSON.stringify(payload || {}),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || "Request could not be completed.");
      }
      return data;
    },

    announce(message) {
      const region = document.getElementById("aria-live-region");
      if (region) {
        region.textContent = "";
        setTimeout(() => {
          region.textContent = message;
        }, 40);
      }
    },

    toast(message) {
      const container = document.getElementById("toast-container");
      if (!container) return;
      const el = document.createElement("div");
      el.className = "toast";
      el.setAttribute("role", "status");
      el.textContent = message;
      container.appendChild(el);
      this.announce(message);
      setTimeout(() => {
        el.remove();
      }, 3400);
    },

    applySettings(settings) {
      if (!settings) return;
      const root = document.documentElement;
      if (settings.theme) root.setAttribute("data-theme", settings.theme);
      if (settings.button_size) root.setAttribute("data-button-size", settings.button_size);
      if (settings.text_size) root.setAttribute("data-text-size", settings.text_size);
      if (settings.interaction_mode) root.setAttribute("data-interaction-mode", settings.interaction_mode);
      window.SAYWELL_SETTINGS = Object.assign({}, window.SAYWELL_SETTINGS || {}, settings);
      try {
        localStorage.setItem("saywell_settings", JSON.stringify(window.SAYWELL_SETTINGS));
      } catch (_err) {
        // Ignore storage quota errors
      }
    },

    getSettings() {
      if (window.SAYWELL_SETTINGS) return window.SAYWELL_SETTINGS;
      try {
        const stored = localStorage.getItem("saywell_settings");
        if (stored) return JSON.parse(stored);
      } catch (_err) {
        // ignore
      }
      return {
        button_size: "large",
        text_size: "medium",
        theme: "light",
        speech_rate: 0.9,
        speech_lang: "en-US",
        speech_voice: "",
        interaction_mode: "standard",
      };
    },

    async copyText(text, successMsg) {
      try {
        await navigator.clipboard.writeText(text);
        this.toast(successMsg || "Copied to clipboard.");
      } catch (_err) {
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
        this.toast(successMsg || "Copied.");
      }
    },
  };

  window.SayWell = SayWell;

  document.addEventListener("DOMContentLoaded", () => {
    // Hydrate guest/offline preferences if server didn't send authenticated settings
    const isAuth = document.body.getAttribute("data-authenticated") === "true";
    if (!isAuth) {
      try {
        const saved = localStorage.getItem("saywell_settings");
        if (saved) SayWell.applySettings(JSON.parse(saved));
      } catch (_err) {
        // ignore
      }
    } else if (window.SAYWELL_SETTINGS) {
      try {
        localStorage.setItem("saywell_settings", JSON.stringify(window.SAYWELL_SETTINGS));
      } catch (_err) {
        // ignore
      }
    }

    // Mobile navigation toggle
    const toggle = document.getElementById("nav-toggle");
    const nav = document.getElementById("main-nav");
    if (toggle && nav) {
      toggle.addEventListener("click", () => {
        const open = nav.classList.toggle("open");
        toggle.setAttribute("aria-expanded", String(open));
      });
    }

    // Declarative copy buttons
    document.querySelectorAll("[data-copy-text]").forEach((btn) => {
      btn.addEventListener("click", () => {
        SayWell.copyText(btn.getAttribute("data-copy-text") || "", "Invitation code copied.");
      });
    });

    // Declarative quick speak buttons (ALWAYS user-initiated click)
    document.querySelectorAll("[data-speak]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const text = btn.getAttribute("data-speak") || "";
        if (text && window.SayWellSpeech) {
          window.SayWellSpeech.speak(text);
        }
      });
    });

    // Confirm destructive actions
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
      form.addEventListener("submit", (event) => {
        const msg = form.getAttribute("data-confirm");
        if (msg && !window.confirm(msg)) {
          event.preventDefault();
        }
      });
    });
  });
})();
