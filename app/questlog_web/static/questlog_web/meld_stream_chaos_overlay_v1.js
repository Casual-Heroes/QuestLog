(function () {
  "use strict";

  const query = new URLSearchParams(window.location.search);
  const mode = query.get("mode") === "horror" ? "horror" : "souls";
  const sessionId = String(query.get("session") || "").trim();
  const apiBase = String(query.get("api") || window.location.origin).replace(/\/$/, "");
  const layout = query.get("layout") === "top" ? "top" : "bottom";
  const scale = Math.max(0.55, Math.min(1.5, Number(query.get("scale") || 1)));
  const apiRoot = `${apiBase}/api/stream/v1/sessions/${encodeURIComponent(sessionId)}`;
  const labels = mode === "horror"
    ? {kicker: "Nightmare wheel", title: "Sanity Collapse", mark: "\u25c9"}
    : {kicker: "Curse wheel", title: "Souls of Chaos", mark: "C"};

  const root = document.documentElement;
  const chaos = document.getElementById("chaos");
  const fill = document.getElementById("fill");
  const value = document.getElementById("value");
  const ready = document.getElementById("ready");
  const eventLabel = document.getElementById("event");
  const offline = document.getElementById("offline");
  document.getElementById("kicker").textContent = labels.kicker;
  document.getElementById("title").textContent = labels.title;
  document.getElementById("sigil-mark").textContent = labels.mark;
  root.dataset.mode = mode;
  root.dataset.layout = layout;
  root.dataset.persistent = query.get("persistent") === "0" ? "false" : "true";
  window.cspSetStyle(root, "--scale", String(scale));

  let cursor = null;
  let stopped = false;
  let snapshotBusy = false;
  let eventsBusy = false;
  let consecutiveFailures = 0;

  function setConnection(ok) {
    consecutiveFailures = ok ? 0 : consecutiveFailures + 1;
    offline.classList.toggle("show", consecutiveFailures >= 3);
  }

  function renderSnapshot(data) {
    const activeMode = String(data && data.session && data.session.active_mode || "");
    root.dataset.active = activeMode === mode ? "true" : "false";
    const meter = data && data.chaos && data.chaos[mode];
    if (!meter) return;
    const current = Math.max(0, Number(meter.current_points || 0));
    const threshold = Math.max(1, Number(meter.threshold_points || 1));
    const percent = Math.max(0, Math.min(100, Number(meter.progress_percent || (current / threshold) * 100)));
    const currentText = String(meter.current_points_text || Math.round(current).toLocaleString());
    const thresholdText = String(meter.threshold_points_text || Math.round(threshold).toLocaleString());
    value.textContent = `${currentText} / ${thresholdText}`;
    window.cspSetStyle(fill, "width", `${percent}%`);
    chaos.classList.toggle("triggered", meter.status === "triggered");
    ready.textContent = meter.status === "triggered" && meter.wheel
      ? String(meter.wheel.outcome_label || "Wheel ready")
      : "Wheel ready";
  }

  function announce(payload, type) {
    if (!payload || payload.mode !== mode) return;
    const points = Number(payload.applied_points || 0);
    const action = String(payload.action_key || "chaos").replace(/_/g, " ");
    eventLabel.textContent = type === "chaos_triggered"
      ? "Maximum chaos \u00b7 wheel unlocked"
      : `${points > 0 ? "+" + points + " \u00b7 " : ""}${action}`;
    eventLabel.classList.remove("show");
    void eventLabel.offsetWidth;
    eventLabel.classList.add("show");
  }

  function announceSupport(payload) {
    if (!payload || payload.mode !== mode) return;
    const applied = Number(payload.chaos && payload.chaos.applied_points || 0);
    eventLabel.textContent = `2× support · ${payload.display_name || "YouTube member"}${applied ? " · +" + applied : ""}`;
    eventLabel.classList.remove("show");
    void eventLabel.offsetWidth;
    eventLabel.classList.add("show");
  }

  async function fetchSnapshot() {
    if (snapshotBusy || stopped || !sessionId) return;
    snapshotBusy = true;
    try {
      const response = await fetch(`${apiRoot}/`, {cache: "no-store", credentials: "omit"});
      if (!response.ok) throw new Error("snapshot unavailable");
      const body = await response.json();
      renderSnapshot(body.data || {});
      setConnection(true);
    } catch (error) {
      setConnection(false);
    } finally {
      snapshotBusy = false;
    }
  }

  async function fetchEvents() {
    if (eventsBusy || stopped || !sessionId) return;
    eventsBusy = true;
    try {
      const after = cursor === null ? "latest" : String(cursor);
      const response = await fetch(`${apiRoot}/events/?after=${encodeURIComponent(after)}`, {cache: "no-store", credentials: "omit"});
      if (!response.ok) throw new Error("events unavailable");
      const body = await response.json();
      const data = body.data || {};
      (data.events || []).forEach(function (event) {
        if (event.type === "scene_mode_changed") {
          root.dataset.active = event.payload && event.payload.active_mode === mode ? "true" : "false";
        }
        if (["chaos_progress", "chaos_triggered", "chaos_held", "chaos_reset"].includes(event.type)) {
          announce(event.payload || {}, event.type);
          fetchSnapshot();
        }
        if (event.type === "support_received") announceSupport(event.payload || {});
      });
      cursor = Number.isSafeInteger(Number(data.next_cursor)) ? Number(data.next_cursor) : cursor;
      setConnection(true);
    } catch (error) {
      setConnection(false);
    } finally {
      eventsBusy = false;
    }
  }

  if (!sessionId) {
    offline.textContent = "Missing QuestLog session";
    offline.classList.add("show");
    return;
  }
  fetchSnapshot();
  fetchEvents();
  const snapshotTimer = window.setInterval(fetchSnapshot, 2200);
  const eventsTimer = window.setInterval(fetchEvents, 1100);
  window.addEventListener("pagehide", function () {
    stopped = true;
    window.clearInterval(snapshotTimer);
    window.clearInterval(eventsTimer);
  }, {once: true});
}());
