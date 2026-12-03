"use strict";

const byId = (id) => document.getElementById(id);
const routes = byId("alfador").dataset;
const csrf = document.querySelector("[name=csrfmiddlewaretoken]").value;
const status = byId("status");
const mic = byId("mic");
const voice = byId("voice");
const character = byId("character");
const play = byId("play");
const voiceModeButton = byId("voice-mode");
const voiceDots = byId("voice-dots");
const researchConsent = byId("research-consent");
const researchReview = byId("research-review");
let connected = false;
let sending = false;
let cursor = 0;
let pollTimer;
let polling = false;
let capture;
let micOpening = false;
let captureEpoch = 0;
let currentAudio;
let voiceQueue = [];
let state = "idle";
let otherBrowser = false;
let conversation;
let renewTimer;
let renewAt = 0;
let renewing = false;
const log = byId("messages");
const historyStatus = byId("history-status");
const olderButton = byId("history-older");
const savedMessages = new Map();
const pendingInputs = new Map();
const earlyReceipts = new Map();
let oldestPage;
let newestMessage = 0;
let loadingHistory = false;
let historyReadFailed = false;

function animate(nextState) {
  state = nextState;
  if (character) character.contentWindow?.postMessage({ alfadorState: state }, location.origin);
  else document.dispatchEvent(new CustomEvent("alfador-voice-state", { detail: state }));
}
character?.addEventListener("load", () => animate(state));

function controls() {
  byId("connect").hidden = connected;
  byId("connect").textContent = otherBrowser ? "Use Alfador here" : "Reconnect";
  byId("send").disabled = !connected || sending || !!capture || micOpening;
  mic.disabled = !connected || sending || micOpening || !navigator.mediaDevices?.getUserMedia
    || typeof MediaRecorder === "undefined";
  byId("stop").disabled = !connected;
  voiceModeButton.disabled = !connected || (!conversation && (
    !!capture || micOpening || sending || !navigator.mediaDevices?.getUserMedia
    || typeof AudioWorkletNode === "undefined" || typeof AudioContext === "undefined"
  ));
  voiceModeButton.textContent = conversation ? "End voice" : "Voice";
  voiceModeButton.setAttribute("aria-pressed", String(!!conversation));
  voiceDots.hidden = !conversation;
}

function message(label, text, className = "", id = null, inputId = null) {
  if (inputId && earlyReceipts.has(inputId)) {
    id = earlyReceipts.get(inputId);
    earlyReceipts.delete(inputId);
  }
  if (typeof text !== "string" || !text) return;
  if (id && savedMessages.has(id)) return;
  const line = document.createElement("p");
  line.className = className;
  const name = document.createElement("strong");
  name.textContent = label + " ";
  line.append(name);
  if (label === "Alfador") {
    // Render standalone QuestLog URLs as links. The rest stays literal text.
    const parts = text.split(/^(https:\/\/questlog\.casual-heroes\.com\/[a-z\d_~.%+/-]+\/)$/gim);
    parts.forEach((part, index) => {
      if (index % 2 && !/%(?:2e|2f|5c|25)/i.test(part)) {
        const link = document.createElement("a");
        link.href = 'https://questlog.casual-heroes.com' + new URL(part).pathname;
        link.textContent = part;
        line.append(link);
      } else line.append(part);
    });
  } else line.append(text);
  if (id) {
    line.dataset.messageId = id;
    savedMessages.set(id, line);
  } else if (inputId) {
    pendingInputs.set(inputId, line);
    if (pendingInputs.size > 256) pendingInputs.delete(pendingInputs.keys().next().value);
  }
  const following = id && Array.from(log.children).find(
    (child) => Number(child.dataset.messageId) > id
  );
  log.insertBefore(line, following || null);
  if (!following) log.scrollTop = log.scrollHeight;
}

function acknowledgeInput(inputId, id) {
  if (!inputId || !Number.isSafeInteger(id)) return;
  const local = pendingInputs.get(inputId);
  if (!local) {
    earlyReceipts.set(inputId, id);
    if (earlyReceipts.size > 256) earlyReceipts.delete(earlyReceipts.keys().next().value);
    return;
  }
  pendingInputs.delete(inputId);
  if (savedMessages.has(id)) local.remove();
  else {
    local.dataset.messageId = id;
    savedMessages.set(id, local);
    const next = Array.from(log.children).find((row) => Number(row.dataset.messageId) > id);
    if (next) log.insertBefore(local, next);
  }
}

function reportUnsaved(receipt) {
  if (receipt.history_unsaved === true) {
    historyReadFailed = false;
    historyStatus.hidden = false;
    historyStatus.textContent = "A message could not be saved to history.";
  }
}

async function loadHistory(older = false) {
  if (!routes.history || loadingHistory || older && !oldestPage) return;
  loadingHistory = true;
  olderButton.disabled = true;
  const oldHeight = log.scrollHeight;
  const oldScroll = log.scrollTop;
  const previousNewest = newestMessage;
  let before = older ? oldestPage : null;
  try {
    do {
      const page = await request(routes.history + (before ? "?before=" + before : ""));
      if (!Array.isArray(page.messages)) throw new Error("Missing history");
      for (const item of page.messages) {
        const user = item.role === "user";
        message(user ? "You" : "Alfador", item.text, user ? "user" : "", item.id);
      }
      newestMessage = Math.max(newestMessage, page.messages.at(-1)?.id || 0);
      before = page.next_before;
      if (older || !previousNewest) oldestPage = before;
      if (older || !previousNewest || page.messages.some((item) => item.id <= previousNewest)) break;
    } while (before);
    if (older) log.scrollTop = oldScroll + log.scrollHeight - oldHeight;
    if (historyReadFailed) historyStatus.hidden = true;
    historyReadFailed = false;
  } catch {
    if (historyStatus.hidden) {
      historyReadFailed = true;
      historyStatus.hidden = false;
      historyStatus.textContent = "Conversation history is temporarily unavailable.";
    }
  } finally {
    olderButton.hidden = !oldestPage;
    olderButton.disabled = false;
    loadingHistory = false;
  }
}
olderButton.addEventListener("click", () => loadHistory(true));

async function request(url, body, type = "application/json") {
  const options = { cache: "no-store", signal: AbortSignal.timeout(12000) };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "X-CSRFToken": csrf, "Content-Type": type };
    options.body = body;
  }
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = new Error("Core unavailable");
    if (response.status === 409) {
      const data = await response.json().catch(() => null);
      if (data?.code === "web_session_in_use") error.code = data.code;
    }
    throw error;
  }
  const data = await response.json();
  if (data.schema !== "alfador.web-body.v1") throw new Error("Unexpected Core response");
  return data;
}

const input = (data) => request(routes.input, JSON.stringify(data));

function report(type, responseId) {
  if (connected) input({ type, response_id: responseId }).catch(disconnect);
}

function clearVoice() {
  const previous = currentAudio;
  currentAudio = null;
  voiceQueue = [];
  voice.pause();
  voice.removeAttribute("src");
  voice.load();
  play.hidden = true;
  if (previous?.started && conversation) conversation.quietUntil = performance.now() + 300;
  if (previous?.started) report("playback.stopped", previous.id);
}

function setResearchReview(url) {
  const valid = typeof url === "string" && /^\/alfador-ai\/research\/[A-Za-z0-9_-]{43}\/$/.test(url);
  researchReview.hidden = !valid;
  if (valid) researchReview.href = url;
  else researchReview.removeAttribute("href");
}

function disconnect(error) {
  connected = false;
  researchConsent.hidden = true;
  setResearchReview(null);
  otherBrowser = error?.code === "web_session_in_use";
  clearTimeout(pollTimer);
  clearTimeout(renewTimer);
  finishVoiceTurn();
  ++captureEpoch;
  if (capture) finishCapture(false);
  endConversation();
  clearVoice();
  status.textContent = otherBrowser
    ? "Alfador is connected in another browser. Switch here to continue."
    : "Core web connection unavailable";
  animate("idle");
  controls();
}

async function tryPlay() {
  const expected = currentAudio;
  if (!expected) return;
  try {
    if (voice.error) voice.load();
    voice.muted = false;
    voice.volume = 1;
    await voice.play();
    if (currentAudio === expected) play.hidden = true;
  } catch (error) {
    if (currentAudio === expected) {
      play.hidden = false;
      status.textContent = error?.name === "NotAllowedError"
        ? "Tap Play voice reply for sound."
        : "Voice playback failed. Tap Play voice reply to retry.";
    }
  }
}

function nextVoice() {
  if (currentAudio || !voiceQueue.length || document.hidden) return;
  currentAudio = { id: voiceQueue.shift(), started: false };
  voice.src = routes.audio.replace("RESPONSE_ID", currentAudio.id);
  play.hidden = false;
  tryPlay();
}

function queueVoice(id, eventCursor) {
  if (typeof id !== "string" || !/^[0-9a-f]{32}$/.test(id)) return;
  try {
    const key = "alfador:last-voice-cursor";
    if (Number(sessionStorage.getItem(key)) >= eventCursor) return;
    sessionStorage.setItem(key, String(eventCursor));
  } catch {
    // Playback still works when this browser disables session storage.
  }
  voiceQueue.push(id);
  nextVoice();
}
play.addEventListener("click", tryPlay);
voice.addEventListener("playing", () => {
  if (!currentAudio) return;
  animate("speaking");
  status.textContent = "Speaking";
  voicePhase("speaking");
  if (!currentAudio.started) {
    currentAudio.started = true;
    report("playback.started", currentAudio.id);
  }
});
voice.addEventListener("ended", () => {
  if (!currentAudio) return;
  report("playback.completed", currentAudio.id);
  currentAudio = null;
  if (conversation) conversation.quietUntil = performance.now() + 300;
  play.hidden = true;
  animate("idle");
  if (!resumeListening()) status.textContent = "Connected to Core";
  nextVoice();
});
voice.addEventListener("error", () => {
  if (!currentAudio) return;
  play.hidden = false;
  animate("idle");
  voicePhase("thinking");
  status.textContent = "Voice playback failed. Tap Play voice reply to retry.";
});

function showEvent(event) {
  switch (event.type) {
    case "research_review":
      setResearchReview(event.review_url);
      break;
    case "reply":
    case "reply_audio":
      if (event.type === "reply") {
        message("Alfador", event.text, "", event.message_id);
        reportUnsaved(event);
        refreshReminders();
      }
      if (event.audio_status === "pending") {
        holdVoiceTurn(conversation, 75000);
        if (!currentAudio) {
          animate("idle");
          status.textContent = "Preparing voice…";
        }
        break;
      }
      finishVoiceTurn();
      if (!currentAudio) {
        animate("idle");
        if (event.audio_status === "text_only") status.textContent = "Core returned a text-only reply.";
        else if (event.audio_status === "unavailable") status.textContent = "Core replied without audio.";
        else status.textContent = "Connected to Core";
      }
      queueVoice(event.response_id, event.cursor);
      if (!currentAudio && event.audio_status !== "pending" && resumeListening()
          && event.audio_status === "unavailable") status.textContent = "Core replied without audio. Listening again.";
      break;
    case "transcript":
      message("You", event.text, "user", event.message_id, event.input_event_id);
      reportUnsaved(event);
      break;
    case "history_saved":
      acknowledgeInput(event.input_event_id, event.message_id);
      break;
    case "receipt":
      message("QuestLog", event.text);
      queueVoice(event.response_id, event.cursor);
      break;
    case "stop_audio":
      clearVoice();
      animate("idle");
      if (!resumeListening() && !conversation?.waiting) status.textContent = "Connected to Core";
      break;
    case "error":
      finishVoiceTurn();
      message("Core", event.text);
      if (!currentAudio) animate("idle");
      status.textContent = "Core could not complete the request";
      if (conversation) {
        voicePhase("listening");
        status.textContent = "Voice reply failed. Listening again.";
      }
      break;
  }
}

const reminderList = byId("reminder-list");
let reminderTimer;
let refreshingReminders = false;
let reminderSignature;

async function refreshReminders() {
  if (!reminderList || !routes.reminders || document.hidden || refreshingReminders) return;
  clearTimeout(reminderTimer);
  refreshingReminders = true;
  try {
    const data = await request(routes.reminders);
    if (!Array.isArray(data.items)) throw new Error("Missing reminders");
    const signature = JSON.stringify(data.items);
    if (signature === reminderSignature) return;
    const rows = data.items.map((item) => {
      const row = document.createElement("li");
      const label = document.createElement("span");
      const due = document.createElement("time");
      label.textContent = item.label;
      due.dateTime = item.local_due;
      due.textContent = (item.status === "due" ? "Due · " : "") + item.display_due;
      row.append(label, due);
      return row;
    });
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.textContent = "No active reminders.";
      rows.push(empty);
    }
    reminderList.replaceChildren(...rows);
    reminderSignature = signature;
  } catch {
    const unavailable = document.createElement("li");
    unavailable.textContent = "Reminders are temporarily unavailable.";
    reminderList.replaceChildren(unavailable);
    reminderSignature = undefined;
  } finally {
    refreshingReminders = false;
    if (!document.hidden) reminderTimer = setTimeout(refreshReminders, 30000);
  }
}

async function poll() {
  if (!connected || document.hidden || polling) return;
  polling = true;
  try {
    const result = await request(routes.events + "?after=" + cursor);
    if (!connected || document.hidden) return;
    if (!Array.isArray(result.events)) throw new Error("Missing events");
    for (const event of result.events) {
      if (!Number.isSafeInteger(event.cursor) || event.cursor <= cursor) continue;
      cursor = event.cursor;
      showEvent(event);
    }
  } catch (error) {
    disconnect(error);
  } finally {
    polling = false;
    if (connected && !document.hidden) pollTimer = setTimeout(poll, 1250);
  }
}

function scheduleRenewal(seconds) {
  clearTimeout(renewTimer);
  renewAt = Number.isInteger(seconds) && seconds >= 5 && seconds <= 600
    ? Date.now() + seconds * 1000 : 0;
  if (renewAt && !document.hidden) renewTimer = setTimeout(renewCore, seconds * 1000);
}

async function renewCore() {
  if (!connected || document.hidden || renewing) return;
  renewing = true;
  try {
    const result = await request(routes.session, "{}");
    if (!connected) return;
    if (result.ready === true) scheduleRenewal(result.renew_in);
    else if (result.consent_required === true) {
      disconnect();
      connect();
    } else scheduleRenewal(10);
  } catch (error) {
    if (error?.code === "web_session_in_use") disconnect(error);
    else if (connected) scheduleRenewal(10);
  } finally {
    renewing = false;
  }
}

async function connect(takeover = false) {
  byId("connect").hidden = true;
  byId("consent").hidden = true;
  researchConsent.hidden = true;
  status.textContent = "Connecting to Core…";
  try {
    const result = await request(routes.session, JSON.stringify(takeover ? { takeover: true } : {}));
    if (result.consent_required === true) {
      status.textContent = "Allow this QuestLog session to use Alfador Core for chat and voice.";
      byId("consent").hidden = false;
      return;
    }
    if (result.ready !== true) throw new Error("Core not ready");
    if (!cursor && Number.isSafeInteger(result.event_cursor)) cursor = result.event_cursor;
    connected = true;
    otherBrowser = false;
    researchConsent.hidden = result.research_enabled === true;
    setResearchReview(result.research_review);
    status.textContent = "Connected to Core";
    scheduleRenewal(result.renew_in);
    controls();
    loadHistory();
    poll();
  } catch (error) {
    disconnect(error);
  }
}
byId("connect").addEventListener("click", () => connect(otherBrowser));
researchConsent.addEventListener("click", async () => {
  researchConsent.disabled = true;
  try {
    const result = await request(routes.consent, JSON.stringify({ approve: true, research: true }));
    if (result.accepted !== true) throw new Error("Research unavailable");
    disconnect();
    await connect();
  } catch {
    status.textContent = "QuestLog game lookups are unavailable. Chat and voice are still connected.";
  } finally {
    researchConsent.disabled = false;
  }
});
byId("consent").addEventListener("click", async () => {
  const button = byId("consent");
  button.disabled = true;
  try {
    const result = await request(routes.consent, JSON.stringify({ approve: true }));
    if (result.accepted !== true) throw new Error("Consent unavailable");
    await connect();
  } catch (error) {
    button.hidden = true;
    disconnect(error);
  } finally {
    button.disabled = false;
  }
});

function voicePhase(phase) {
  if (conversation) voiceDots.dataset.phase = phase;
}

function resumeListening() {
  if (!conversation?.node || !connected || conversation.waiting || currentAudio || document.hidden) return false;
  voicePhase("listening");
  status.textContent = "Listening…";
  return true;
}

let replyTimer;

function finishVoiceTurn() {
  clearTimeout(replyTimer);
  replyTimer = undefined;
  if (!conversation) return;
  conversation.waiting = false;
}

function holdVoiceTurn(active, timeout = 195000) {
  clearTimeout(replyTimer);
  if (active?.node) {
    active.waiting = true;
    voicePhase("thinking");
  }
  const timer = setTimeout(() => {
    if (replyTimer !== timer || (active && conversation !== active)) return;
    input({ type: "interrupt" }).then(() => {
      if (replyTimer !== timer || (active && conversation !== active)) return;
      finishVoiceTurn();
      animate("idle");
      status.textContent = "Reply timed out. Try sending your message again.";
      if (resumeListening()) status.textContent = "Reply timed out. Listening again.";
    }).catch(disconnect);
  }, timeout);
  replyTimer = timer;
}

function endConversation() {
  const active = conversation;
  if (!active) return;
  conversation = undefined;
  finishVoiceTurn();
  if (active.node) {
    active.node.port.onmessage = null;
    active.node.disconnect();
  }
  active.stream?.getTracks().forEach((track) => track.stop());
  active.context.close().catch(() => {});
  controls();
}

async function submitVoiceTurn(active, recording) {
  holdVoiceTurn(active);
  status.textContent = "Thinking…";
  animate("thinking");
  try {
    await input({ type: "speech.started" });
    await input({ type: "speech.ended" });
    if (conversation !== active || document.hidden) return;
    const result = await request(routes.input, recording, "audio/wav");
    if (result.accepted !== true) throw new Error("Recording rejected");
  } catch (error) {
    if (conversation === active) disconnect(error);
  }
}

voiceModeButton.addEventListener("click", async () => {
  if (conversation) {
    const hadTurn = conversation.waiting || currentAudio;
    endConversation();
    if (hadTurn) {
      clearVoice();
      input({ type: "interrupt" }).catch(disconnect);
    }
    animate("idle");
    status.textContent = "Connected to Core";
    return;
  }
  if (!connected || capture || micOpening || sending || document.hidden) return;

  let active;
  try {
    const context = new AudioContext();
    active = { context, waiting: false, turn: new AlfadorVoiceTurn(context.sampleRate), quietUntil: 0 };
    conversation = active;
    controls();
    voicePhase("listening");
    status.textContent = "Opening microphone…";
    const resumed = context.resume().then(() => true, () => false);
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
    });
    if (conversation !== active || document.hidden) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    active.stream = stream;
    if (!await resumed || !context.audioWorklet) throw new Error("Voice capture unavailable");
    await context.audioWorklet.addModule(routes.voiceWorklet);
    if (conversation !== active || document.hidden) return;
    const node = new AudioWorkletNode(context, "alfador-voice-input", { channelCount: 1 });
    active.node = node;
    node.addEventListener("processorerror", () => {
      if (conversation !== active) return;
      endConversation();
      status.textContent = "Hands-free voice stopped. You can still use Talk.";
    });
    for (const track of stream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        if (conversation !== active) return;
        endConversation();
        status.textContent = "Microphone disconnected.";
      });
    }
    node.port.onmessage = ({ data }) => {
      if (conversation !== active || !connected || document.hidden) return;
      if (active.waiting || currentAudio || sending || performance.now() < active.quietUntil) {
        if (active.turn.preRoll.length) active.turn.reset();
        return;
      }
      const event = active.turn.accept(data);
      if (event?.started) {
        voicePhase("hearing");
        status.textContent = "Hearing you…";
      } else if (event?.finished) {
        if (event.recording) submitVoiceTurn(active, event.recording);
        else resumeListening();
      }
    };
    context.createMediaStreamSource(stream).connect(node).connect(context.destination);
    resumeListening();
  } catch {
    if (active && conversation !== active) return;
    endConversation();
    status.textContent = "Hands-free microphone unavailable. You can still use Talk.";
  }
});

const composer = byId("composer");
const promptField = byId("prompt");

promptField.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey
      || event.isComposing || event.keyCode === 229
      || !window.matchMedia("(any-pointer: fine) and (any-hover: hover)").matches) return;

  event.preventDefault();
  const send = byId("send");
  if (!event.repeat && !send.disabled && promptField.value.trim()) composer.requestSubmit(send);
});

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const draft = promptField.value;
  const text = draft.trim();
  if (!connected || sending || capture || micOpening || !text) return;
  clearVoice();
  sending = true;
  holdVoiceTurn(conversation);
  controls();
  status.textContent = "Sending…";
  animate("thinking");
  try {
    const result = await input({ type: "text", text });
    if (result.accepted !== true) throw new Error("Input rejected");
    message("You", text, "user", result.message_id, result.input_event_id);
    reportUnsaved(result);
    if (promptField.value === draft) promptField.value = "";
  } catch (error) {
    disconnect(error);
  } finally {
    sending = false;
    controls();
  }
});

function finishCapture(send) {
  const active = capture;
  if (!active) return;
  capture = null;
  active.send = send;
  clearTimeout(active.timer);
  if (active.recorder.state !== "inactive") active.recorder.stop();
  active.stream.getTracks().forEach((track) => track.stop());
  mic.setAttribute("aria-pressed", "false");
  mic.textContent = "Talk";
  sending = send;
  controls();
}

mic.addEventListener("click", async () => {
  if (capture) {
    finishCapture(true);
    return;
  }
  if (!connected || sending || micOpening) return;
  endConversation();
  micOpening = true;
  const epoch = ++captureEpoch;
  controls();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    if (epoch !== captureEpoch || !connected || document.hidden) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    const mimeType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"]
      .find((type) => MediaRecorder.isTypeSupported(type));
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : {});
    const active = { recorder, stream, chunks: [], bytes: 0, send: false };
    recorder.addEventListener("dataavailable", ({ data }) => {
      if (!data.size) return;
      active.bytes += data.size;
      if (active.bytes > 2 * 1024 * 1024) {
        active.send = false;
        if (capture === active) finishCapture(false);
        status.textContent = "Recording was too large";
        return;
      }
      active.chunks.push(data);
    });
    recorder.addEventListener("error", () => {
      if (capture === active) finishCapture(false);
      status.textContent = "Recording failed. You can still type.";
    });
    recorder.addEventListener("stop", async () => {
      if (capture === active) finishCapture(false);
      try {
        if (connected) await active.started.then(() => input({ type: "speech.ended" }));
        if (active.send && connected && epoch === captureEpoch && active.bytes) {
          holdVoiceTurn();
          status.textContent = "Transcribing…";
          animate("thinking");
          const type = recorder.mimeType.split(";")[0];
          const result = await request(routes.input, new Blob(active.chunks, { type }), type);
          if (result.accepted !== true) throw new Error("Recording rejected");
        }
      } catch (error) {
        disconnect(error);
      } finally {
        if (active.send || epoch === captureEpoch) sending = false;
        controls();
      }
    });
    clearVoice();
    recorder.start(250);
    capture = active;
    active.started = input({ type: "speech.started" });
    active.started.catch(disconnect);
    active.timer = setTimeout(() => finishCapture(true), 20000);
    mic.setAttribute("aria-pressed", "true");
    mic.textContent = "Send recording";
    status.textContent = "Recording";
    animate("summoned");
  } catch {
    stream?.getTracks().forEach((track) => track.stop());
    status.textContent = "Microphone unavailable. You can still type.";
  } finally {
    micOpening = false;
    controls();
  }
});

byId("stop").addEventListener("click", () => {
  ++captureEpoch;
  if (capture) finishCapture(false);
  clearVoice();
  finishVoiceTurn();
  animate("idle");
  if (!resumeListening()) status.textContent = "Connected to Core";
  input({ type: "interrupt" }).catch(disconnect);
});

function pauseBody() {
  clearTimeout(pollTimer);
  clearTimeout(reminderTimer);
  clearTimeout(renewTimer);
  ++captureEpoch;
  if (capture) finishCapture(false);
  const voiceWasOpen = !!conversation;
  endConversation();
  clearVoice();
  if (voiceWasOpen) status.textContent = "Voice paused. Tap Voice to resume.";
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) pauseBody();
  else {
    refreshReminders();
    loadHistory();
    if (connected) {
      if (renewAt) renewTimer = setTimeout(renewCore, Math.max(0, renewAt - Date.now()));
      poll();
    }
  }
});
window.addEventListener("pagehide", pauseBody);
if (document.body.classList.contains("alfador-dock")) {
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") window.parent.postMessage({ alfadorDock: "close" }, location.origin);
  });
}
refreshReminders();
loadHistory().finally(() => connect());
