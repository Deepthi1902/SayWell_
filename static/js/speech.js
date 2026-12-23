/* SpeakEase / SayWell - Female-First Natural Text-to-Speech Wrapper
 * IMPORTANT:
 * - Always prefers the best available natural FEMALE voice for the selected
 *   language (Telugu, Hindi, English, etc.) and avoids male voices by default.
 * - Never auto-speaks without explicit user action (button click / recognition finish when user requests).
 */

(function () {
  "use strict";

  const synth = typeof window !== "undefined" && "speechSynthesis" in window
    ? window.speechSynthesis
    : null;

  let lastText = "";
  let lastLang = "";
  let cachedVoices = [];

  // Well-known female voice identifiers across Windows, macOS, Android, iOS & Chrome
  const FEMALE_HINTS = [
    "female", "woman", "girl",
    // Microsoft Neural / Edge / Windows female voices
    "aria", "jenny", "zira", "susan", "hazel", "libby", "sonia", "maisie",
    "neerja", "swara", "shruti", "kavya", "pallavi", "ananya", "divya", "heera", "kalpana",
    // Apple / macOS / iOS female voices
    "samantha", "victoria", "karen", "moira", "tessa", "serena", "fiona", "lekha", "veena", "vani",
    // Google & Android female voices
    "aditi", "priya", "raveena", "google हिन्दी", "google తెలుగు", "google us english",
    "google uk english female", "google english", "telugu", "hindi", "natural"
  ];

  // Well-known male voice identifiers to avoid as default
  const MALE_HINTS = [
    "male", " man", "boy",
    "david", "mark", "george", "daniel", "alex", "fred", "thomas", "oliver", "ryan",
    "madhur", "prabhat", "mohan", "valluvar", "ravi", "rishi", "guy", "andrew", "brian",
    "christopher", "eric", "google uk english male"
  ];

  function loadVoices() {
    if (!synth) return [];
    cachedVoices = synth.getVoices() || [];
    return cachedVoices;
  }

  function scoreFemaleVoice(voice, targetLang) {
    const name = (voice.name || "").toLowerCase();
    const vLang = (voice.lang || "").toLowerCase();
    const tLang = (targetLang || "en-US").toLowerCase();
    const tPrefix = tLang.split("-")[0];

    let score = 0;

    // 1. Language matching (highest priority)
    if (vLang === tLang) score += 100;
    else if (vLang.startsWith(tPrefix)) score += 70;
    else if (tPrefix === "en" && vLang.startsWith("en")) score += 60;
    else score -= 40;

    // 2. Female voice preference (avoid male default!)
    const looksFemale = FEMALE_HINTS.some((h) => name.includes(h));
    const looksMale = MALE_HINTS.some((h) => name.includes(h));

    if (name.includes("female") || name.includes("google uk english female")) score += 45;
    if (looksFemale) score += 30;
    if (looksMale && !name.includes("female")) score -= 60;

    // 3. Natural / Neural / Google cloud quality boost
    if (name.includes("natural") || name.includes("neural") || name.includes("online")) score += 14;
    if (name.includes("google")) score += 8;

    return score;
  }

  function findBestFemaleVoice(preferredName, preferredLang) {
    const voices = cachedVoices.length ? cachedVoices : loadVoices();
    if (!voices.length) return null;

    if (preferredName) {
      const exact = voices.find((v) => v.name === preferredName);
      if (exact) return exact;
    }

    const ranked = voices
      .map((v) => ({ v, score: scoreFemaleVoice(v, preferredLang) }))
      .sort((a, b) => b.score - a.score);

    return ranked.length ? ranked[0].v : voices[0];
  }

  function updateBar(visible, text, voiceName) {
    const bar = document.getElementById("speech-bar");
    const label = document.getElementById("speech-bar-text");
    if (!bar) return;
    if (visible) {
      if (label) {
        const shortText = text.length > 46 ? text.slice(0, 46) + "..." : text;
        label.textContent = voiceName ? `${shortText}` : shortText;
      }
      bar.hidden = false;
    } else {
      bar.hidden = true;
    }
  }

  const SayWellSpeech = {
    isSupported() {
      return Boolean(synth && typeof window.SpeechSynthesisUtterance === "function");
    },

    getVoices() {
      return cachedVoices.length ? cachedVoices : loadVoices();
    },

    getBestFemaleVoice(lang) {
      return findBestFemaleVoice("", lang || this.getPreferredLang());
    },

    getPreferredLang() {
      const settings = window.SayWell ? window.SayWell.getSettings() : {};
      return settings.speech_lang || "en-IN";
    },

    getLastText() {
      return lastText;
    },

    speak(text, overrideOptions) {
      const clean = (text || "").trim();
      if (!clean) {
        if (window.SayWell) window.SayWell.toast("Type, speak, or tap a symbol first.");
        return false;
      }

      const settings = window.SayWell ? window.SayWell.getSettings() : {};
      const opts = overrideOptions || {};
      const lang = String(opts.lang ?? settings.speech_lang ?? "en-IN");
      const rate = Number(opts.rate ?? settings.speech_rate ?? 0.92);
      const explicitVoice = String(opts.voice ?? settings.speech_voice ?? "");

      lastText = clean;
      lastLang = lang;

      if (!this.isSupported()) {
        if (window.SayWell) {
          window.SayWell.toast("Text-to-Speech is not supported in this browser. Your message is shown on screen.");
        }
        return false;
      }

      synth.cancel();

      const utter = new SpeechSynthesisUtterance(clean);
      utter.lang = lang;
      utter.rate = Math.max(0.5, Math.min(1.5, Number.isFinite(rate) ? rate : 0.92));
      // Gently warm, natural pitch suitable for clear female speech
      utter.pitch = 1.06;

      const voice = findBestFemaleVoice(explicitVoice, lang);
      if (voice) {
        utter.voice = voice;
        if (!utter.lang) utter.lang = voice.lang;
      }

      utter.onstart = () => updateBar(true, clean, voice ? voice.name : "");
      utter.onend = () => updateBar(false, "");
      utter.onerror = () => updateBar(false, "");

      updateBar(true, clean, voice ? voice.name : "");
      synth.speak(utter);
      return true;
    },

    stop() {
      if (synth) synth.cancel();
      updateBar(false, "");
    },

    repeat() {
      if (!lastText) {
        if (window.SayWell) window.SayWell.toast("No previous message to repeat yet.");
        return false;
      }
      return this.speak(lastText, lastLang ? { lang: lastLang } : undefined);
    },

    populateVoiceSelect(selectEl, selectedVoice, filterLang) {
      if (!selectEl) return;
      const voices = this.getVoices();
      const currentValue = selectedVoice !== undefined ? selectedVoice : selectEl.value;
      const lang = filterLang || this.getPreferredLang();
      const bestAuto = findBestFemaleVoice("", lang);

      selectEl.innerHTML = "";
      const defaultOpt = document.createElement("option");
      defaultOpt.value = "";
      defaultOpt.textContent = bestAuto
        ? `Auto Female Voice (${bestAuto.name} · ${bestAuto.lang})`
        : "Automatic (Best Available Female Voice)";
      selectEl.appendChild(defaultOpt);

      if (!voices.length) return;

      const sorted = voices
        .slice()
        .sort((a, b) => scoreFemaleVoice(b, lang) - scoreFemaleVoice(a, lang));

      sorted.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = v.name;
        const lower = (v.name || "").toLowerCase();
        const tag = FEMALE_HINTS.some((h) => lower.includes(h))
          ? " · Female/Recommended"
          : MALE_HINTS.some((h) => lower.includes(h))
            ? " · Male"
            : "";
        opt.textContent = `${v.name} (${v.lang})${tag}`;
        if (v.name === currentValue) opt.selected = true;
        selectEl.appendChild(opt);
      });
    },
  };

  window.SayWellSpeech = SayWellSpeech;

  if (synth && "onvoiceschanged" in synth) {
    synth.onvoiceschanged = () => {
      loadVoices();
      document.querySelectorAll("select[data-voice-select]").forEach((sel) => {
        const langSel = document.getElementById(sel.getAttribute("data-lang-target") || "speech_lang");
        const pref = sel.getAttribute("data-selected-voice") || sel.value;
        SayWellSpeech.populateVoiceSelect(sel, pref, langSel ? langSel.value : "");
      });
      document.dispatchEvent(new CustomEvent("saywell:voices-ready"));
    };
  }

  document.addEventListener("DOMContentLoaded", () => {
    loadVoices();

    const stopBtn = document.getElementById("speech-bar-stop");
    const repeatBtn = document.getElementById("speech-bar-repeat");
    if (stopBtn) stopBtn.addEventListener("click", () => SayWellSpeech.stop());
    if (repeatBtn) repeatBtn.addEventListener("click", () => SayWellSpeech.repeat());

    document.querySelectorAll("select[data-voice-select]").forEach((sel) => {
      const langSel = document.getElementById(sel.getAttribute("data-lang-target") || "speech_lang");
      const pref = sel.getAttribute("data-selected-voice") || "";
      SayWellSpeech.populateVoiceSelect(sel, pref, langSel ? langSel.value : "");
      if (langSel) {
        langSel.addEventListener("change", () => {
          SayWellSpeech.populateVoiceSelect(sel, "", langSel.value);
        });
      }
    });
  });
})();
