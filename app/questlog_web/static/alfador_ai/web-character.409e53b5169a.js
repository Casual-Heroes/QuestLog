"use strict";

window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.origin !== window.location.origin) return;
  const state = event.data?.alfadorState;
  if (["idle", "summoned", "thinking", "speaking"].includes(state)) {
    document.body.dataset.voice = state;
  }
});
