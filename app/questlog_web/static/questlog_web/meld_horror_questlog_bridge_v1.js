/* QuestLog -> Meld Horror presentation bridge.
 *
 * Include this file after the Meld element's trigger functions. The bridge
 * consumes only server-verified Horror actions and invokes a fixed allowlist
 * of presentation functions already defined by the element.
 */
(function () {
  "use strict";

  const script = document.currentScript;
  const sessionId = String(script && script.dataset.session || "").trim();
  const renderer = String(script && script.dataset.renderer || "invocations")
    .trim().toLowerCase();
  const pollMs = Math.max(350, Number(script && script.dataset.pollMs || 500));
  const allowedRenderers = new Set([
    "invocations", "curses", "jumpscares", "banner", "relics",
  ]);
  const allowedCommands = new Set([
    "sanity", "scare", "ritual", "hunt", "flashlight", "scream",
    "footstep", "heartbeat", "whisper", "crow", "roar", "laugh",
  ]);

  if (!/^[a-f0-9]{32}$/i.test(sessionId) || !allowedRenderers.has(renderer)) {
    console.error("[QuestLog Horror] Invalid bridge configuration.");
    return;
  }

  const apiRoot = `https://questlog.casual-heroes.com/api/stream/v1/sessions/${sessionId}`;
  const seen = new Set();
  const seenOrder = [];
  let cursor = 0;
  let initialized = false;
  let stopped = false;

  function remember(executionId) {
    if (!executionId || seen.has(executionId)) return false;
    seen.add(executionId);
    seenOrder.push(executionId);
    if (seenOrder.length > 250) seen.delete(seenOrder.shift());
    return true;
  }

  function safeCall(name, args) {
    const fn = window[name];
    if (typeof fn !== "function") {
      console.warn(`[QuestLog Horror] ${renderer} is missing ${name}().`);
      return;
    }
    fn.apply(window, args || []);
  }

  function durationSeconds(payload, fallback) {
    const seconds = Math.ceil(Number(payload.duration_ms || 0) / 1000);
    return Math.max(1, Math.min(15, seconds || fallback));
  }

  function renderInvocations(command, payload) {
    const action = {
      sanity: "whisper",
      scare: "scare",
      ritual: "whisper",
      hunt: "roar",
      scream: "scream",
      footstep: "footstep",
      heartbeat: "heartbeat",
      whisper: "whisper",
      crow: "crow",
      roar: "roar",
      laugh: "laugh",
    }[command];
    if (action) safeCall("triggerHorrorScare", [action, payload.display_name || "STREAM VIEWER"]);
  }

  function renderCurses(command, payload) {
    const duration = durationSeconds(payload, 8);
    if (command === "sanity") safeCall("triggerInvertCurse", [duration]);
    else if (command === "hunt") safeCall("triggerFogCurse", [duration]);
    else if (command === "flashlight") safeCall("triggerNightVisionCurse", [duration]);
  }

  function renderJumpscare(command) {
    if (["scare", "scream", "roar"].includes(command)) safeCall("triggerJumpScare");
  }

  function renderBanner(payload) {
    safeCall("queueAlert", [
      "HORROR LIVE // VIEWER INVOCATION",
      String(payload.display_name || "UNKNOWN SOUL").toUpperCase(),
      String(payload.action_name || "HORROR ACTION").toUpperCase(),
    ]);
  }

  function renderRelic(command) {
    if (["scare", "scream", "roar"].includes(command)) safeCall("incrementScare", [1]);
  }

  function renderEvent(event) {
    if (!event || event.type !== "horror_action") return;
    const payload = event.payload || {};
    const command = String(payload.command || "").toLowerCase();
    const targets = Array.isArray(payload.renderer_targets) ? payload.renderer_targets : [];
    if (payload.status !== "applied" || payload.active_mode !== "horror") return;
    if (!allowedCommands.has(command) || !targets.includes(renderer)) return;
    if (!remember(String(payload.execution_id || `cursor:${event.cursor}`))) return;

    window.dispatchEvent(new CustomEvent("questlog:horror-action", {detail: payload}));
    if (renderer === "invocations") renderInvocations(command, payload);
    else if (renderer === "curses") renderCurses(command, payload);
    else if (renderer === "jumpscares") renderJumpscare(command);
    else if (renderer === "banner") renderBanner(payload);
    else if (renderer === "relics") renderRelic(command);
  }

  async function getEvents(after) {
    const response = await fetch(`${apiRoot}/events/?after=${encodeURIComponent(after)}`, {
      cache: "no-store",
      credentials: "omit",
    });
    if (!response.ok) throw new Error(`event feed returned ${response.status}`);
    const body = await response.json();
    return body.data || {};
  }

  async function poll() {
    let failures = 0;
    while (!stopped) {
      try {
        if (!initialized) {
          const data = await getEvents("latest");
          cursor = Number(data.next_cursor || 0);
          initialized = true;
          console.info(`[QuestLog Horror] ${renderer} connected at cursor ${cursor}.`);
        } else {
          const data = await getEvents(cursor);
          const events = Array.isArray(data.events) ? data.events : [];
          events.forEach(renderEvent);
          cursor = Number(data.next_cursor || cursor);
        }
        failures = 0;
      } catch (error) {
        failures = Math.min(failures + 1, 8);
        console.warn("[QuestLog Horror] Poll failed:", error.message);
      }
      const delay = Math.min(10000, pollMs * Math.max(1, failures));
      await new Promise((resolve) => window.setTimeout(resolve, delay));
    }
  }

  window.addEventListener("pagehide", function () { stopped = true; }, {once: true});
  poll();
})();
