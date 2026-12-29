/* ArthaSaathi Voice Input Module (v8)
 * Fills #chatInput from SpeechRecognition and auto-sends once on end
 * by calling window.sendMessageText() directly (same flow as manual Send).
 */
(function () {
  "use strict";

  const SpeechRecognitionCtor = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  let recognition = null;
  let listening = false;
  let fallbackTried = false;
  let lastVoiceActivityAt = 0;
  let autoSentForSession = false;

  function getEls() {
    return {
      input: document.getElementById("chatInput"),
      micBtn: document.getElementById("micBtn"),
    };
  }

  function focusEditableInput() {
    const { input } = getEls();
    if (!input) return;
    input.disabled = false;
    input.readOnly = false;
    input.focus();
    try {
      const end = input.value.length;
      input.setSelectionRange(end, end);
    } catch (_) { }
  }

  function isListening() {
    return listening;
  }

  function isInPostVoiceCooldown() {
    return listening || Date.now() - lastVoiceActivityAt < 1000;
  }

  function triggerVoiceAutoSend() {
    if (autoSentForSession) return;
    const { input } = getEls();
    const text = input ? input.value.trim() : "";
    if (!text) return;
    if (window.isAppBusy && window.isAppBusy()) return;
    if (typeof window.sendMessageText !== "function") return;
    autoSentForSession = true;
    window.sendMessageText(text);
  }

  function stopVoiceInput(silent) {
    if (silent) autoSentForSession = true;
    listening = false;
    lastVoiceActivityAt = Date.now();
    const { micBtn, input } = getEls();
    if (micBtn) micBtn.classList.remove("listening");
    if (recognition) {
      try {
        recognition.stop();
      } catch (_) { }
    }
    if (silent) return;
    const val = input ? input.value.trim() : "";
    if (val) {
      triggerVoiceAutoSend();
    } else if (typeof window.hideStatusBar === "function") {
      window.hideStatusBar();
    }
  }

  function startRecognitionWithLang(lang) {
    const { input, micBtn } = getEls();
    if (!input) return;

    try {
      const currentRec = new SpeechRecognitionCtor();
      recognition = currentRec;
      autoSentForSession = false;
      recognition.lang = lang;
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.maxAlternatives = 1;

      const baseValue = input.value.trim();

      recognition.onstart = function () {
        if (recognition !== currentRec) return;
        listening = true;
        lastVoiceActivityAt = Date.now();
        if (micBtn) micBtn.classList.add("listening");
        if (typeof window.showStatusBar === "function") {
          window.showStatusBar(
            `Listening... (${lang}) — matladandi, ayyaka automatic ga send avuthundi`,
            "listening",
            "Stop",
            function () { stopVoiceInput(false); }
          );
        }
      };

      recognition.onaudiostart = function () {
        // Listening indicator only — no submit or send.
        lastVoiceActivityAt = Date.now();
      };

      recognition.onspeechend = function () {
        // User stopped speaking — do NOT submit or send.
        lastVoiceActivityAt = Date.now();
      };

      recognition.onresult = function (event) {
        // ONLY fill the input box value — never send or submit.
        lastVoiceActivityAt = Date.now();
        let finalTranscript = "";
        let interimTranscript = "";
        for (let i = 0; i < event.results.length; i++) {
          const chunk = event.results[i][0].transcript;
          if (event.results[i].isFinal) finalTranscript += chunk;
          else interimTranscript += chunk;
        }
        const combined = (finalTranscript || interimTranscript).trim();
        if (combined) {
          input.disabled = false;
          input.readOnly = false;
          input.value = baseValue ? `${baseValue} ${combined}`.trim() : combined;
          focusEditableInput();
        }
      };

        recognition.onerror = function (event) {
          if (recognition !== currentRec) return;
          if (event.error === "language-not-supported" && lang === "te-IN" && !fallbackTried) {
            fallbackTried = true;
            startRecognitionWithLang("en-IN");
            return;
          }
          listening = false;
          lastVoiceActivityAt = Date.now();
          if (micBtn) micBtn.classList.remove("listening");
          if (typeof window.showStatusBar !== "function") return;
          if (event.error === "not-allowed" || event.error === "service-not-allowed") {
            window.showStatusBar("Mic permission denied. Browser settings lo allow cheyandi, leda type chey.", "warning");
          } else if (event.error === "no-speech") {
            window.showStatusBar("Voice vinapadaledu, malli try cheyandi leda type chey.", "warning");
          } else {
            window.showStatusBar("Voice support ledhu, type chey", "warning");
          }
        };

        recognition.onend = function () {
          if (recognition !== currentRec) return;
          listening = false;
          lastVoiceActivityAt = Date.now();
          if (micBtn) micBtn.classList.remove("listening");
          const val = input.value.trim();
          if (val) {
            triggerVoiceAutoSend();
          } else if (typeof window.hideStatusBar === "function") {
            window.hideStatusBar();
          }
        };

        recognition.start();
      } catch (_) {
        if (lang === "te-IN" && !fallbackTried) {
          fallbackTried = true;
          startRecognitionWithLang("en-IN");
          return;
        }
        listening = false;
        if (typeof window.showStatusBar === "function") {
          window.showStatusBar("Voice support ledhu, type chey", "warning");
        }
      }
    }

  function toggleVoiceInput(event) {
      if (event) {
        event.preventDefault();
        event.stopPropagation();
      }
      if (window.isAppBusy && window.isAppBusy()) return;
      if (!SpeechRecognitionCtor) {
        if (typeof window.showStatusBar === "function") {
          window.showStatusBar("Voice support ledhu, type chey", "warning");
        }
        if (typeof window.appendChatMessage === "function") {
          window.appendChatMessage("agent", "Voice support ledhu, type chey", "ArthaSaathi • Voice");
        }
        return;
      }
      if (listening) {
        stopVoiceInput(false);
        return;
      }
      fallbackTried = false;
      startRecognitionWithLang("te-IN");
    }

    window.ArthaSaathiVoice = {
      isListening,
      isInPostVoiceCooldown,
      stopVoiceInput,
      toggleVoiceInput,
    };
  }) ();
