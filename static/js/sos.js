/* SpeakEase / SayWell - Loud Local SOS Alarm & Stop Control
 *
 * - Clicking the SOS button IMMEDIATELY plays a loud, clear, repeating
 *   emergency beep sound directly on the SAME device.
 * - Does NOT send the beep to the caregiver's device.
 * - Does NOT ask questions, show pop-ups, or redirect.
 * - Keeps repeating continuously until the user clicks "Stop Alarm".
 * - Respects browser/system volume limits (never attempts to bypass them).
 */

(function () {
  "use strict";

  const LOUD_SOS_URL = "/static/audio/loud-sos-beep.wav";

  // -------------------------------------------------------------------------
  // Loud Repeating Local SOS Beep Engine (WAV + High-Gain Web Audio Backup)
  // -------------------------------------------------------------------------
  const LocalSosAlarm = {
    audioEl: null,
    audioCtx: null,
    compressor: null,
    masterGain: null,
    sirenTimer: null,
    active: false,
    blocked: false,

    ensureAudioEl() {
      if (!this.audioEl) {
        this.audioEl =
          document.getElementById("saywell-local-sos-audio") || new Audio(LOUD_SOS_URL);
        this.audioEl.src = LOUD_SOS_URL;
        this.audioEl.loop = true;
        this.audioEl.volume = 1.0; // Max safe browser level (respects OS volume)
        this.audioEl.preload = "auto";
      }
      return this.audioEl;
    },

    ensureAudioGraph() {
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextCtor) return null;
      if (!this.audioCtx) {
        this.audioCtx = new AudioContextCtor();
        this.compressor = this.audioCtx.createDynamicsCompressor();
        this.compressor.threshold.setValueAtTime(-12, this.audioCtx.currentTime);
        this.compressor.knee.setValueAtTime(10, this.audioCtx.currentTime);
        this.compressor.ratio.setValueAtTime(6, this.audioCtx.currentTime);
        this.compressor.attack.setValueAtTime(0.003, this.audioCtx.currentTime);
        this.compressor.release.setValueAtTime(0.15, this.audioCtx.currentTime);

        this.masterGain = this.audioCtx.createGain();
        this.masterGain.gain.setValueAtTime(0.95, this.audioCtx.currentTime);

        this.compressor.connect(this.masterGain);
        this.masterGain.connect(this.audioCtx.destination);
      }
      return this.audioCtx;
    },

    playWebAudioBurst() {
      if (!this.active) return false;
      try {
        const ctx = this.ensureAudioGraph();
        if (!ctx) return false;
        if (ctx.state === "suspended") ctx.resume();

        const now = ctx.currentTime;
        const pattern = [
          { offset: 0.0, dur: 0.22, f1: 1050, f2: 2100 },
          { offset: 0.28, dur: 0.24, f1: 1320, f2: 2640 },
        ];
        pattern.forEach((p) => {
          const osc1 = ctx.createOscillator();
          const osc2 = ctx.createOscillator();
          const env = ctx.createGain();

          osc1.type = "square";
          osc2.type = "triangle";
          osc1.frequency.setValueAtTime(p.f1, now + p.offset);
          osc2.frequency.setValueAtTime(p.f2, now + p.offset);

          env.gain.setValueAtTime(0.001, now + p.offset);
          env.gain.exponentialRampToValueAtTime(0.75, now + p.offset + 0.01);
          env.gain.setValueAtTime(0.75, now + p.offset + p.dur - 0.02);
          env.gain.exponentialRampToValueAtTime(0.001, now + p.offset + p.dur);

          osc1.connect(env);
          osc2.connect(env);
          env.connect(this.compressor);

          osc1.start(now + p.offset);
          osc2.start(now + p.offset);
          osc1.stop(now + p.offset + p.dur + 0.02);
          osc2.stop(now + p.offset + p.dur + 0.02);
        });
        return true;
      } catch (_err) {
        return false;
      }
    },

    startWebAudioLoop() {
      if (this.sirenTimer) return;
      this.playWebAudioBurst();
      this.sirenTimer = setInterval(() => {
        if (this.active) this.playWebAudioBurst();
      }, 820);
    },

    stopWebAudioLoop() {
      if (this.sirenTimer) {
        clearInterval(this.sirenTimer);
        this.sirenTimer = null;
      }
    },

    async start() {
      if (this.active && !this.blocked) return true;
      this.active = true;
      this.blocked = false;

      // Initialize Web Audio context inside the user gesture for immediate reliability
      try {
        const ctx = this.ensureAudioGraph();
        if (ctx && ctx.state === "suspended") {
          ctx.resume().catch(() => {});
        }
      } catch (_err) {
        // continue with HTMLAudioElement
      }

      const audio = this.ensureAudioEl();
      audio.loop = true;
      audio.muted = false;
      audio.volume = 1.0;

      let wavPlaying = false;
      try {
        audio.currentTime = 0;
        await audio.play();
        wavPlaying = true;
      } catch (_err) {
        wavPlaying = false;
      }

      // Layer the Web Audio backup only if WAV playback was blocked or failed
      if (!wavPlaying) {
        const fallbackOk = this.playWebAudioBurst();
        if (fallbackOk) {
          this.startWebAudioLoop();
          this.blocked = false;
          return true;
        }
        this.blocked = true;
        return false;
      }

      this.stopWebAudioLoop();
      this.blocked = false;
      return true;
    },

    stop() {
      this.active = false;
      this.blocked = false;
      this.stopWebAudioLoop();
      if (this.audioEl) {
        try {
          this.audioEl.pause();
          this.audioEl.currentTime = 0;
        } catch (_err) {
          // ignore
        }
      }
    },
  };

  window.SayWellSosAlarm = LocalSosAlarm;

  function setAlarmUI(active, message, isBlocked) {
    const bar = document.getElementById("local-sos-alarm-bar");
    const statusText = document.getElementById("local-sos-alarm-status");
    const blockedWarn = document.getElementById("local-sos-blocked-warn");

    if (bar) bar.hidden = !active;
    if (statusText && message) statusText.textContent = message;
    if (blockedWarn) blockedWarn.hidden = !(active && isBlocked);

    document.querySelectorAll("[data-stop-local-sos]").forEach((btn) => {
      btn.hidden = !active;
    });
    document.querySelectorAll("[data-local-sos]").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  function initLocalSosControls() {
    const stopAll = (statusTargetIds) => {
      LocalSosAlarm.stop();
      setAlarmUI(false, "", false);
      (statusTargetIds || []).forEach((id) => {
        const el = document.getElementById(id);
        if (el) {
          el.textContent = "Alarm stopped. Press SOS anytime if you need help.";
        }
      });
      if (window.SayWell) {
        window.SayWell.announce("Emergency alarm stopped.");
        window.SayWell.toast("Emergency alarm stopped.");
      }
    };

    const statusTargets = new Set();
    document.querySelectorAll("[data-local-sos]").forEach((btn) => {
      const tId = btn.getAttribute("data-sos-status");
      if (tId) statusTargets.add(tId);

      btn.addEventListener("click", async () => {
        const targetEl = tId ? document.getElementById(tId) : null;
        // Start loud repeating beep IMMEDIATELY on this same device.
        // Do NOT send to caregivers, do NOT show pop-ups, do NOT redirect.
        const started = await LocalSosAlarm.start();

        if (started) {
          const msg =
            "LOUD SOS ALARM IS SOUNDING ON THIS DEVICE. Click Stop Alarm to silence.";
          setAlarmUI(true, msg, false);
          if (targetEl) targetEl.textContent = msg;
          if (window.SayWell) window.SayWell.announce("Emergency alarm sounding.");
        } else {
          const msg =
            "Browser blocked automatic audio playback. Click Play Alarm Now or check your device volume/mute switch.";
          setAlarmUI(true, msg, true);
          if (targetEl) targetEl.textContent = msg;
          if (window.SayWell) window.SayWell.toast(msg);
        }
      });
    });

    const stopTargetsList = Array.from(statusTargets);

    document.querySelectorAll("[data-stop-local-sos]").forEach((btn) => {
      btn.addEventListener("click", () => stopAll(stopTargetsList));
    });

    const barStopBtn = document.getElementById("local-sos-stop-btn");
    if (barStopBtn) {
      barStopBtn.addEventListener("click", () => stopAll(stopTargetsList));
    }

    const retryPlayBtn = document.getElementById("local-sos-retry-play");
    if (retryPlayBtn) {
      retryPlayBtn.addEventListener("click", async () => {
        const ok = await LocalSosAlarm.start();
        if (ok) {
          const msg =
            "LOUD SOS ALARM IS SOUNDING ON THIS DEVICE. Click Stop Alarm to silence.";
          setAlarmUI(true, msg, false);
        }
      });
    }

    // Ensure alarm is cleanly paused if user leaves page
    window.addEventListener("beforeunload", () => {
      if (LocalSosAlarm.active) LocalSosAlarm.stop();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initLocalSosControls();
  });
})();
