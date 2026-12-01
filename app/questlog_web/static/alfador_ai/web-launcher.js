"use strict";

(() => {
  const launcher = document.getElementById("alfador-launcher");
  const frameSlot = launcher.querySelector("[data-alfador-frame]");
  const close = launcher.querySelector("[data-alfador-close]");
  let frame;

  function collapse() {
    launcher.open = false;
    launcher.querySelector("summary").focus();
  }

  launcher.addEventListener("toggle", () => {
    if (launcher.open && !frame) {
      frame = document.createElement("iframe");
      frame.title = "Alfador quick chat";
      frame.allow = "microphone 'self'";
      frame.referrerPolicy = "no-referrer";
      frame.src = launcher.dataset.dock;
      frameSlot.append(frame);
    } else if (!launcher.open && frame) {
      frame.remove();
      frame = undefined;
    }
  });
  close.hidden = false;
  close.addEventListener("click", collapse);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && launcher.open && launcher.contains(document.activeElement)) {
      collapse();
    }
  });
  window.addEventListener("message", (event) => {
    if (frame && event.origin === location.origin && event.source === frame.contentWindow
        && event.data?.alfadorDock === "close") {
      collapse();
    }
  });
})();
