/* SpeakEase / SayWell - Native Language Speech Recognition Module
 *
 * Ensures spoken sentences (e.g., "I need water") appear AUTOMATICALLY and
 * IMMEDIATELY inside the main typing board in Telugu (te-IN), Hindi (hi-IN),
 * English (en-IN / en-US / en-GB), Tamil, Malayalam, Spanish, or French.
 */

(function () {
  "use strict";

  const LANG_STORAGE_KEY = "saywell_voice_lang";
  const LANG_LABELS = {
    "te-IN": "Telugu (తెలుగు)",
    "hi-IN": "Hindi (हिन्दी)",
    "en-IN": "English (India)",
    "en-US": "English (US)",
    "en-GB": "English (UK)",
    "ta-IN": "Tamil (தமிழ்)",
    "ml-IN": "Malayalam (മലയാളം)",
    "es-ES": "Spanish (Español)",
    "fr-FR": "French (Français)",
  };

  function getSpeechRecognitionCtor() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function joinSpeech(base, addition) {
    const b = (base || "").trim();
    const a = (addition || "").trim();
    if (!b) return a;
    if (!a) return b;
    return `${b} ${a}`;
  }

  function setTypingBoardValue(inputEl, text) {
    inputEl.value = text;
    // Notify any listeners (such as Communication Board) that text changed via speech
    inputEl.dispatchEvent(new Event("input", { bubbles: true }));
    inputEl.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function initVoiceWidget(widget) {
    const langSelect = widget.querySelector("[data-vr-lang]");
    const micBtn = widget.querySelector("[data-vr-mic]");
    const micLabel = widget.querySelector("[data-vr-mic-label]");
    const statusEl = widget.querySelector("[data-vr-status]");
    const indicatorEl = widget.querySelector("[data-vr-indicator]");
    const editBtn = widget.querySelector("[data-vr-edit]");
    const speakBtn = widget.querySelector("[data-vr-speak]");
    const repeatBtn = widget.querySelector("[data-vr-repeat]");
    const targetId = widget.getAttribute("data-target-input");
    const targetInput = targetId ? document.getElementById(targetId) : null;

    if (!micBtn || !targetInput) return;

    // Restore preferred language (localStorage -> saved settings -> en-IN)
    const savedLang =
      localStorage.getItem(LANG_STORAGE_KEY) ||
      (window.SAYWELL_SETTINGS && window.SAYWELL_SETTINGS.speech_lang) ||
      "en-IN";
    if (langSelect && Array.from(langSelect.options).some((o) => o.value === savedLang)) {
      langSelect.value = savedLang;
    }

    function currentLang() {
      return (langSelect && langSelect.value) || savedLang || "en-IN";
    }

    function setStatus(text, type) {
      if (!statusEl) return;
      statusEl.textContent = text;
      statusEl.className = "vr-status" + (type ? ` is-${type}` : "");
      statusEl.hidden = !text;
    }

    function setListeningUI(listening) {
      micBtn.classList.toggle("is-listening", listening);
      micBtn.setAttribute("aria-pressed", String(listening));
      if (micLabel) {
        micLabel.textContent = listening ? "Stop Listening" : "Speak (Microphone)";
      }
      if (indicatorEl) {
        indicatorEl.hidden = !listening;
      }
    }

    if (langSelect) {
      langSelect.addEventListener("change", () => {
        const lang = langSelect.value;
        try {
          localStorage.setItem(LANG_STORAGE_KEY, lang);
        } catch (_err) {
          // ignore
        }
        if (window.SayWell) {
          window.SAYWELL_SETTINGS = Object.assign({}, window.SAYWELL_SETTINGS || {}, {
            speech_lang: lang,
          });
          try {
            localStorage.setItem("saywell_settings", JSON.stringify(window.SAYWELL_SETTINGS));
          } catch (_err) {
            // ignore
          }
        }
        setStatus(
          `Language set to ${LANG_LABELS[lang] || lang}. Tap Speak (Microphone) and talk naturally.`,
          "info"
        );
      });
    }

    const RecognitionCtor = getSpeechRecognitionCtor();
    if (!RecognitionCtor) {
      micBtn.disabled = true;
      setStatus(
        "Speech recognition is not supported in this browser. Please open SpeakEase in Google Chrome or Microsoft Edge, or type / tap pictures below.",
        "error"
      );
      return;
    }

    let recognition = null;
    let isListening = false;
    let baseText = "";
    let sessionFinal = "";
    let hadError = false;

    function stopListening() {
      if (recognition && isListening) {
        try {
          recognition.stop();
        } catch (_err) {
          // ignore
        }
      }
      isListening = false;
      setListeningUI(false);
    }

    micBtn.addEventListener("click", () => {
      if (isListening) {
        stopListening();
        const current = targetInput.value.trim();
        setStatus(
          current
            ? `Finished listening. Your text is in the typing board: “${current}”`
            : "Stopped listening.",
          current ? "success" : "info"
        );
        return;
      }

      const lang = currentLang();
      // Preserve whatever the user had typed before starting this recognition session
      baseText = targetInput.value.trim();
      sessionFinal = "";
      hadError = false;

      recognition = new RecognitionCtor();
      recognition.lang = lang;
      recognition.continuous = true; // Capture complete sentences without cutting off early
      recognition.interimResults = true; // Show live spoken words in the typing board immediately
      recognition.maxAlternatives = 1;

      recognition.onstart = () => {
        isListening = true;
        setListeningUI(true);
        setStatus(
          `Listening in ${LANG_LABELS[lang] || lang}... Speak your full sentence (e.g., "I need water").`,
          "listening"
        );
        if (window.SayWell) {
          window.SayWell.announce(`Listening in ${LANG_LABELS[lang] || lang}.`);
        }
      };

      recognition.onresult = (event) => {
        // Always rebuild the entire session transcript from event.results[0..n-1]
        // so full sentences are never lost, clipped, or overwritten!
        let rebuiltFinal = "";
        let rebuiltInterim = "";
        for (let i = 0; i < event.results.length; i += 1) {
          const res = event.results[i];
          const text = res && res[0] ? String(res[0].transcript || "") : "";
          if (res.isFinal) {
            rebuiltFinal = joinSpeech(rebuiltFinal, text);
          } else {
            rebuiltInterim = joinSpeech(rebuiltInterim, text);
          }
        }
        sessionFinal = rebuiltFinal;
        const liveSessionText = joinSpeech(rebuiltFinal, rebuiltInterim);
        const fullText = joinSpeech(baseText, liveSessionText);

        // Write directly into the main typing board!
        setTypingBoardValue(targetInput, fullText);
        targetInput.dispatchEvent(
          new CustomEvent("saywell:speech-recognized", {
            bubbles: true,
            detail: {
              text: fullText,
              sessionText: liveSessionText,
              isFinal: !rebuiltInterim && Boolean(rebuiltFinal),
              lang,
            },
          })
        );

        if (liveSessionText) {
          setStatus(
            `Recognized in ${LANG_LABELS[lang] || lang} (added to typing board): “${liveSessionText}”`,
            rebuiltInterim ? "listening" : "success"
          );
        }
      };

      recognition.onerror = (event) => {
        hadError = true;
        isListening = false;
        setListeningUI(false);
        const code = event.error;
        if (code === "not-allowed" || code === "service-not-allowed") {
          setStatus(
            "Microphone permission was denied. Please allow microphone access in your browser address bar and try again.",
            "error"
          );
        } else if (code === "no-speech") {
          setStatus(
            "No speech was detected. Please check your microphone, tap Speak (Microphone), and speak clearly.",
            "error"
          );
        } else if (code === "audio-capture") {
          setStatus("No microphone was found on this device.", "error");
        } else if (code === "network") {
          setStatus(
            "Speech recognition needs an internet connection in this browser.",
            "error"
          );
        } else if (code === "aborted") {
          setStatus("Listening stopped.", "info");
        } else if (code === "language-not-supported") {
          setStatus(
            `Your browser does not support ${LANG_LABELS[lang] || lang} speech recognition. Try switching language or using Chrome/Edge.`,
            "error"
          );
        } else {
          setStatus(`Speech recognition error (${code}). Please try again.`, "error");
        }
      };

      recognition.onend = () => {
        isListening = false;
        setListeningUI(false);
        if (!hadError && sessionFinal) {
          const finalFull = joinSpeech(baseText, sessionFinal);
          setTypingBoardValue(targetInput, finalFull);
          setStatus(
            `Added to typing board (${LANG_LABELS[lang] || lang}): “${sessionFinal}”`,
            "success"
          );
          if (window.SayWell) {
            window.SayWell.announce(`Added to typing board: ${sessionFinal}`);
          }
        }
      };

      try {
        recognition.start();
      } catch (_err) {
        isListening = false;
        setListeningUI(false);
        setStatus("Could not start microphone. Please try again.", "error");
      }
    });

    if (editBtn) {
      editBtn.addEventListener("click", () => {
        targetInput.focus();
        targetInput.setSelectionRange(targetInput.value.length, targetInput.value.length);
        setStatus("Edit your message directly inside the typing board.", "info");
      });
    }

    if (speakBtn) {
      speakBtn.addEventListener("click", () => {
        window.SayWellSpeech.speak(targetInput.value, { lang: currentLang() });
      });
    }

    if (repeatBtn) {
      repeatBtn.addEventListener("click", () => {
        if (!window.SayWellSpeech.getLastText() && targetInput.value.trim()) {
          window.SayWellSpeech.speak(targetInput.value, { lang: currentLang() });
        } else {
          window.SayWellSpeech.repeat();
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-voice-recognition]").forEach(initVoiceWidget);
  });
})();
