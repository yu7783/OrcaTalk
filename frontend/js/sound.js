/**
 * Lightweight Web Audio synthesizer for OrcaTalk notification chimes
 * and optional Web Notification API alerts.
 */
window.MomoSound = (() => {
  let audioCtx = null;
  let enabled = localStorage.getItem("orcatalk_sound_enabled") !== "false";

  function getContext() {
    if (!audioCtx && (window.AudioContext || window.webkitAudioContext)) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      audioCtx = new Ctx();
    }
    if (audioCtx && audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function unlock() {
    getContext();
    if (
      "Notification" in window &&
      window.isSecureContext &&
      Notification.permission === "default"
    ) {
      Notification.requestPermission().catch(() => {});
    }
  }

  function isEnabled() {
    return enabled;
  }

  function toggle() {
    enabled = !enabled;
    localStorage.setItem("orcatalk_sound_enabled", String(enabled));
    if (enabled) unlock();
    return enabled;
  }

  function playMessageChime() {
    if (!enabled) return;
    const ctx = getContext();
    if (!ctx) return;

    const now = ctx.currentTime;
    const notes = [880, 1174.66]; // A5 -> D6 soft notification chime
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.085);

      gain.gain.setValueAtTime(0.0001, now + idx * 0.085);
      gain.gain.exponentialRampToValueAtTime(0.09, now + idx * 0.085 + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.085 + 0.22);

      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + idx * 0.085);
      osc.stop(now + idx * 0.085 + 0.24);
    });
  }

  function playReadTick() {
    if (!enabled) return;
    const ctx = getContext();
    if (!ctx) return;

    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(660, now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.04, now + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.08);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.09);
  }

  function notifyBackground(title, body) {
    if (!document.hidden) return;
    if (
      "Notification" in window &&
      window.isSecureContext &&
      Notification.permission === "granted"
    ) {
      try {
        new Notification(title, {
          body,
          icon: "/icons/icon.svg",
          tag: "orcatalk-msg",
        });
      } catch (_) {
        // Ignore on unsupported mobile browsers
      }
    }
  }

  return {
    unlock,
    isEnabled,
    toggle,
    playMessageChime,
    playReadTick,
    notifyBackground,
  };
})();
