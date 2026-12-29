(() => {
  "use strict";
  const host = document.getElementById("elric-portrait");
  if (!host || !window.ElricMustang) return;
  const hero = host.closest(".hero");
  let scene;
  let mood = "idle";

  function update(value) {
    if (value === "listening") value = "summoned";
    if (value === "reconnecting") value = "standby";
    if (value === "chatting") value = "speaking";
    if (!window.ElricMustang.STATES.includes(value)) return;
    mood = value;
    scene.setState(mood);
    const image = host.querySelector(".elric-mustang");
    image.setAttribute("aria-label", `Elric and ${host.dataset.companion}, ${mood}`);
  }

  function syncMotion() {
    if (hero.hasAttribute("data-motion-paused")) {
      scene.setMotion(false);
    } else if (hero.hasAttribute("data-motion-opt-in") &&
               document.getElementById("dashboard-motion-toggle")) {
      scene.setMotion(true);
    } else {
      host.querySelector(".elric-mustang").removeAttribute("data-motion");
    }
  }
  const observer = new MutationObserver((changes) => {
    if (!scene) return;
    if (changes.some(change => change.attributeName === "data-voice")) update(hero.dataset.voice);
    syncMotion();
  });
  function receive(event) {
    if (event.origin !== location.origin || event.source !== window.parent) return;
    update(event.data?.alfadorState);
  }
  function voice(event) {
    update(event.detail);
  }
  function start() {
    if (scene) return;
    host.replaceChildren();
    scene = window.ElricMustang.mount(host);
    if (hero) {
      observer.observe(hero, { attributes: true, attributeFilter: [
        "data-voice", "data-motion-paused", "data-motion-opt-in",
      ] });
      syncMotion();
      document.addEventListener("alfador-voice-state", voice);
    } else {
      window.addEventListener("message", receive);
    }
    update(hero?.dataset.voice || mood);
  }
  window.addEventListener("pagehide", () => {
    observer.disconnect();
    document.removeEventListener("alfador-voice-state", voice);
    window.removeEventListener("message", receive);
    scene?.destroy();
    scene = null;
  });
  window.addEventListener("pageshow", start);
  start();
})();
