(() => {
  'use strict';

  const byId = (id) => document.getElementById(id);
  const hero = document.querySelector('.hero');
  const liveHome = document.body.hasAttribute('data-live-home');
  const voice = byId('voice');
  const mic = byId('mic');
  // Existing workers may still be serving an earlier preview template.
  const originalFamiliar = hero.querySelector('.familiar');
  if (originalFamiliar) {
    const portrait = document.createElement('img');
    portrait.alt = 'Janus, Alfador’s cat';
    originalFamiliar.parentElement.removeAttribute('aria-hidden');
    originalFamiliar.className = 'janus';
    originalFamiliar.replaceChildren(portrait);
  }
  const janus = document.querySelector('.janus');
  if (janus && !janus.querySelector('.janus-tail')) {
    const assets = new URL('.', document.currentScript.src);
    const portrait = janus.querySelector('img');
    portrait.className = 'janus-body';
    portrait.src = new URL('dashboard-janus-body.webp', assets).href;
    const tail = document.createElement('img');
    tail.className = 'janus-tail';
    tail.alt = '';
    tail.src = new URL('dashboard-janus-tail.webp', assets).href;
    janus.prepend(tail);
  }
  const tail = janus?.querySelector('.janus-tail');
  const bars = Array.from(hero.querySelectorAll('.voice-wave i'));
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const energyCanvas = byId('dashboard-energy');
  const energyContext = energyCanvas?.getContext('2d');
  let energyWidth = 0;
  let energyHeight = 0;
  let rippleTime = 0;
  let ripplePainted = 0;
  let ribbonLight;

  function ribbonY(position, band, time) {
    const phase = position * 6.3 - time * .44 + band * 1.75;
    return energyHeight * (.20 + band * .24 - position * .11
      + .11 * Math.sin(phase) + .045 * Math.sin(phase * 1.57 + time * .21));
  }

  function paintEnergy() {
    energyContext.clearRect(0, 0, energyWidth, energyHeight);
    energyContext.strokeStyle = ribbonLight;
    for (let band = 0; band < 3; band++) {
      for (let strand = 0; strand < 6; strand++) {
        energyContext.beginPath();
        for (let point = 0; point <= 48; point++) {
          const position = point / 48;
          const spread = Math.sin(position * Math.PI) * (strand - 2.5);
          const y = ribbonY(position, band, rippleTime + strand * .13) + spread * 5;
          const x = energyWidth * position;
          if (point === 0) energyContext.moveTo(x, y);
          else energyContext.lineTo(x, y);
        }
        energyContext.globalAlpha = strand === 2 ? .32 : .7;
        energyContext.lineWidth = strand === 2 ? 22 : 1.15;
        energyContext.stroke();
      }
    }
    for (let index = 0; index < 21; index++) {
      const position = ((index * .382 + rippleTime * .018) % 1);
      const y = ribbonY(position, index % 3, rippleTime) + Math.sin(index * 2.1 + rippleTime) * 16;
      energyContext.fillStyle = index % 3 === 0 ? '#b17bdf' : '#5dc7e9';
      energyContext.globalAlpha = .16 + .14 * Math.sin(index + rippleTime);
      energyContext.beginPath();
      energyContext.arc(position * energyWidth, y, 1 + (index % 3) * .3, 0, Math.PI * 2);
      energyContext.fill();
    }
    energyContext.globalAlpha = 1;
  }

  function resizeEnergy() {
    energyWidth = window.innerWidth;
    energyHeight = window.innerHeight;
    const scale = Math.min(window.devicePixelRatio || 1, 1.25);
    energyCanvas.width = Math.round(energyWidth * scale);
    energyCanvas.height = Math.round(energyHeight * scale);
    energyContext.setTransform(scale, 0, 0, scale, 0, 0);
    ribbonLight = energyContext.createLinearGradient(0, 0, energyWidth, 0);
    ribbonLight.addColorStop(0, '#297ea600');
    ribbonLight.addColorStop(.15, '#348fbe54');
    ribbonLight.addColorStop(.40, '#5ac5eb7a');
    ribbonLight.addColorStop(.68, '#537bc85e');
    ribbonLight.addColorStop(.86, '#a273d66a');
    ribbonLight.addColorStop(1, '#a273d600');
    paintEnergy();
  }
  if (energyContext) {
    resizeEnergy();
    window.addEventListener('resize', resizeEnergy);
  }

  const roomLight = document.createElement('div');
  roomLight.className = 'room-light';
  roomLight.setAttribute('aria-hidden', 'true');
  hero.prepend(roomLight);

  const roomControls = document.createElement('div');
  roomControls.className = 'room-controls';
  const liveMotionControl = byId('dashboard-motion-toggle');
  const motion = liveMotionControl || document.createElement('button');
  if (!liveHome) {
    motion.type = 'button';
    motion.className = 'button';
    roomControls.append(motion);
    hero.append(roomControls);
  }

  // A silent synthetic phrase envelope. There is no microphone or audio engine in the preview.
  const syllables = [0, .48, .86, .28, .1, .68, .96, .44, .18, 0, 0, .31, .8, .47, .12, 0, .67, .91, .38, .14, 0, 0];
  let voiceStarted = performance.now();
  let animationFrame = 0;
  let lastFrame = 0;
  let sceneStarted = performance.now();
  let motionPaused = false;
  const liveRibbons = document.querySelector('.dashboard-ribbons');
  let heroVisible = true;
  let allowMotion = liveHome && !liveRibbons;
  const poseProperties = ['--wizard-lift', '--wizard-travel', '--wizard-yaw', '--wizard-pitch'];
  const poses = {
    idle: { x: 0, lift: 12, yaw: 0, pitch: 0, arc: 5, duration: 1.25 },
    listening: { x: 24, lift: 13, yaw: -8, pitch: 5, arc: -9, duration: .86 },
    thinking: { x: -23, lift: 24, yaw: 10, pitch: -3, arc: 8, duration: 1.05 },
    speaking: { x: 0, lift: 12, yaw: 0, pitch: 3, arc: 8, duration: .95 },
    muted: { x: 0, lift: 6, yaw: 0, pitch: 0, arc: 0, duration: .9 },
    reconnecting: { x: -10, lift: 9, yaw: 4, pitch: 0, arc: 0, duration: .95 },
  };
  let pose = { x: 0, lift: 0, yaw: 0, pitch: 0 };
  let fromPose = pose;
  let poseElapsed = 0;
  let energy = 0;
  const latestMessage = byId('latest-message');
  let exchangeTimer = 0;
  let previousMessage = '';

  function voiceEnergy(state, seconds) {
    if (state === 'speaking') {
      const beat = (seconds / .17) % syllables.length;
      const index = Math.floor(beat);
      const blend = beat - index;
      return syllables[index] * (1 - blend) + syllables[(index + 1) % syllables.length] * blend;
    }
    if (state === 'listening') return .24 + .12 * Math.sin(seconds * 5);
    if (state === 'thinking') return .32 + .15 * Math.sin(seconds * 3.2);
    return 0;
  }

  function animate(now) {
    const delta = Math.max(0, Math.min(.05, (now - lastFrame) / 1000));
    lastFrame = now;
    if (energyContext && !document.body.hasAttribute('data-desktop-preview')) {
      rippleTime += delta;
      if (now - ripplePainted >= 40) {
        paintEnergy();
        ripplePainted = now;
      }
    }
    const sceneTime = Math.max(0, (now - sceneStarted) / 1000);
    const state = hero.dataset.voice;
    const elapsed = Math.max(0, (now - voiceStarted) / 1000);
    const target = poses[state];
    poseElapsed = Math.min(target.duration, poseElapsed + delta);
    const progress = poseElapsed / target.duration;
    const ease = progress * progress * (3 - 2 * progress);
    const arc = Math.sin(Math.PI * progress) ** 2;
    pose = {
      x: fromPose.x + (target.x - fromPose.x) * ease,
      lift: fromPose.lift + (target.lift - fromPose.lift) * ease + target.arc * arc,
      yaw: fromPose.yaw + (target.yaw - fromPose.yaw) * ease,
      pitch: fromPose.pitch + (target.pitch - fromPose.pitch) * ease,
    };
    energy += (voiceEnergy(state, elapsed) - energy) * (1 - Math.exp(-delta / .055));
    hero.style.setProperty('--wizard-travel', pose.x.toFixed(2) + 'px');
    const floatAmplitude = liveMotionControl && state === 'idle' ? 12 : 6;
    hero.style.setProperty('--wizard-lift', (-pose.lift - floatAmplitude * Math.sin(sceneTime * 1.15)).toFixed(2) + 'px');
    hero.style.setProperty('--wizard-yaw', pose.yaw.toFixed(2) + 'deg');
    hero.style.setProperty('--wizard-pitch', pose.pitch.toFixed(2) + 'deg');

    // Janus's tail runs independently while he stays seated.
    if (tail) tail.style.setProperty('--tail-angle', (8 * Math.sin(sceneTime * 1.55)).toFixed(2) + 'deg');
    roomLight.style.setProperty('--lamp-glow', (.63 + .11 * Math.sin(sceneTime * 3)).toFixed(2));
    if (state === 'speaking' || state === 'listening' || state === 'thinking') {
      hero.style.setProperty('--voice-energy', energy.toFixed(3));
      hero.style.setProperty('--voice-orbit', ((sceneTime * 54) % 360).toFixed(1) + 'deg');
      bars.forEach((bar, index) => {
        const ripple = .64 + .28 * Math.sin(elapsed * 17 + index * .96);
        bar.style.setProperty('--bar-level', (.48 + energy * (1.4 + ripple)).toFixed(2));
      });
    }
    animationFrame = window.requestAnimationFrame(animate);
  }

  function resetVoiceMotion() {
    hero.style.removeProperty('--voice-energy');
    hero.style.removeProperty('--voice-orbit');
    bars.forEach((bar) => bar.style.removeProperty('--bar-level'));
  }

  function updateMotion() {
    window.cancelAnimationFrame(animationFrame);
    resetVoiceMotion();
    poseProperties.forEach((property) => hero.style.removeProperty(property));
    pose = { x: 0, lift: 0, yaw: 0, pitch: 0 };
    fromPose = pose;
    poseElapsed = 0;
    energy = 0;
    roomLight.style.removeProperty('--lamp-glow');
    tail?.style.removeProperty('--tail-angle');
    const reduced = reducedMotion.matches && !allowMotion;
    const playing = !reduced && !motionPaused;
    const heroPlaying = playing && (!liveRibbons || heroVisible);
    if (liveMotionControl) {
      liveRibbons.toggleAttribute('data-motion-paused', !playing || document.hidden);
      liveRibbons.toggleAttribute('data-motion-opt-in', allowMotion);
    } else if (liveRibbons) {
      liveRibbons.toggleAttribute('data-motion-paused', document.hidden);
    }
    hero.toggleAttribute('data-motion-paused', !heroPlaying || document.hidden);
    hero.toggleAttribute('data-motion-opt-in', heroPlaying && allowMotion);
    motion.textContent = playing ? 'Pause motion' : 'Play motion';
    if (heroPlaying && !document.hidden) {
      sceneStarted = performance.now();
      lastFrame = sceneStarted;
      animationFrame = window.requestAnimationFrame(animate);
    }
  }

  motion.addEventListener('click', () => {
    const wasPlaying = !motionPaused && (!reducedMotion.matches || allowMotion);
    allowMotion = !wasPlaying;
    motionPaused = wasPlaying;
    updateMotion();
  });
  const grid = byId('dashboard-panels');
  const viewButtons = Array.from(document.querySelectorAll('[data-dashboard-view]'));
  const dashboardNav = document.querySelector('.dashboard-nav');
  const attention = byId('attention');
  const previewControls = document.querySelector('.preview-controls');
  const heroPosition = document.createComment('Desktop position of Alfador');
  const controlsPosition = document.createComment('Desktop position of preview controls');
  const compactLayout = window.matchMedia('(max-width: 680px)');
  hero.before(heroPosition);
  previewControls?.before(controlsPosition);

  function positionMobileOverview() {
    const focused = document.activeElement;
    if (compactLayout.matches) {
      attention.before(hero);
      attention.after(dashboardNav);
      if (previewControls) dashboardNav.after(previewControls);
    } else {
      heroPosition.after(hero);
      attention.before(dashboardNav);
      if (previewControls) controlsPosition.after(previewControls);
    }
    if (focused && focused !== document.body && document.activeElement !== focused) {
      focused.focus({ preventScroll: true });
    }
  }
  compactLayout.addEventListener('change', positionMobileOverview);
  positionMobileOverview();

  function showDashboardView(view) {
    grid.dataset.view = view;
    hero.hidden = view !== 'overview';
    byId('overview-summary').hidden = view !== 'overview';
    viewButtons.forEach((button) => {
      const selected = button.dataset.dashboardView === view;
      if (button.tagName === 'A') {
        if (selected) button.setAttribute('aria-current', 'page');
        else button.removeAttribute('aria-current');
      } else {
        button.setAttribute('aria-pressed', String(selected));
      }
    });
    Array.from(grid.children).forEach((panel) => {
      panel.hidden = (panel.dataset.panelView || 'overview') !== view;
    });
  }
  function keepDashboardView(event, control) {
    if (control.tagName !== 'A') return true;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
    window.history.replaceState(null, '', control.href);
    event.preventDefault();
    return true;
  }
  viewButtons.forEach((button) => button.addEventListener('click', (event) => {
    if (keepDashboardView(event, button)) showDashboardView(button.dataset.dashboardView);
  }));
  document.querySelectorAll('[data-open-view]').forEach((button) => {
    button.addEventListener('click', (event) => {
      if (!keepDashboardView(event, button)) return;
      const { openView, openFocus } = button.dataset;
      showDashboardView(openView);
      byId(openFocus || 'view-' + openView)?.focus();
    });
  });

  reducedMotion.addEventListener('change', () => {
    if (!liveMotionControl) allowMotion = liveHome && !liveRibbons;
    updateMotion();
  });
  document.addEventListener('visibilitychange', updateMotion);
  if (liveRibbons) {
    const observeHero = new IntersectionObserver(([entry]) => {
      if (heroVisible === entry.isIntersecting) return;
      heroVisible = entry.isIntersecting;
      updateMotion();
    });
    observeHero.observe(hero);
  }
  updateMotion();
  if (liveMotionControl) liveMotionControl.hidden = false;

  if (liveHome) {
    document.addEventListener('alfador-voice-state', (event) => {
      const state = event.detail === 'summoned' ? 'listening' : event.detail;
      if (!Object.hasOwn(poses, state) || hero.dataset.voice === state) return;
      fromPose = pose;
      poseElapsed = 0;
      voiceStarted = performance.now();
      hero.dataset.voice = state;
      const badge = byId('voice-status');
      if (badge) badge.textContent = state[0].toUpperCase() + state.slice(1);
    });
    setupSecurityWatch();
    setupLiveReport();
    return;
  }

  const voiceLabels = {
    idle: 'Idle',
    listening: 'Listening',
    thinking: 'Thinking',
    speaking: 'Speaking',
    muted: 'Muted',
    reconnecting: 'Reconnecting',
  };

  function setVoice(state) {
    if (!Object.hasOwn(voiceLabels, state)) return;
    if (hero.dataset.voice !== state) {
      fromPose = pose;
      poseElapsed = 0;
    }
    hero.dataset.voice = state;
    voice.value = state;
    byId('voice-status').textContent = voiceLabels[state];
    voiceStarted = performance.now();
    resetVoiceMotion();
    mic.setAttribute('aria-pressed', String(state === 'listening'));
    mic.querySelector('.icon').textContent = state === 'muted' ? '\uf131' : '\uf130';
  }

  function stopExchange() {
    if (!exchangeTimer) return;
    window.clearTimeout(exchangeTimer);
    exchangeTimer = 0;
    latestMessage.textContent = previousMessage;
  }

  function advanceExchange() {
    if (hero.dataset.voice === 'listening') {
      setVoice('thinking');
      exchangeTimer = window.setTimeout(advanceExchange, 1550);
    } else if (hero.dataset.voice === 'thinking') {
      setVoice('speaking');
      latestMessage.textContent = 'I’m here, Ry. The Companion contract is on your dashboard whenever you’re ready.';
      exchangeTimer = window.setTimeout(advanceExchange, 4200);
    } else {
      exchangeTimer = 0;
      setVoice('idle');
    }
  }

  voice.addEventListener('change', () => {
    stopExchange();
    setVoice(voice.value);
  });
  mic.setAttribute('aria-label', 'Play a simulated exchange with Alfador');
  mic.addEventListener('click', () => {
    if (exchangeTimer) {
      stopExchange();
      setVoice('idle');
      return;
    }
    previousMessage = latestMessage.textContent;
    setVoice('listening');
    exchangeTimer = window.setTimeout(advanceExchange, 1450);
  });
  const dashboardCall = byId('dashboard-call');
  const desktopPreview = byId('desktop-preview');
  const companionStatus = byId('companion-status');
  const companionInput = byId('companion-input');
  const companionHistory = byId('companion-history');

  function endDashboardCall() {
    dashboardCall.setAttribute('aria-pressed', 'false');
    dashboardCall.textContent = 'Call Alfador';
    companionStatus.textContent = 'Demo chat · Text only';
    stopExchange();
    setVoice('idle');
  }

  dashboardCall.addEventListener('click', () => {
    if (dashboardCall.getAttribute('aria-pressed') === 'true') {
      endDashboardCall();
      return;
    }
    stopExchange();
    dashboardCall.setAttribute('aria-pressed', 'true');
    dashboardCall.textContent = 'End call';
    companionStatus.textContent = 'Dashboard call · Silent demo';
    mic.click();
  });

  desktopPreview.addEventListener('click', () => {
    const showing = document.body.toggleAttribute('data-desktop-preview');
    desktopPreview.setAttribute('aria-pressed', String(showing));
    desktopPreview.textContent = showing ? 'Back to dashboard' : 'Desktop overlay preview';
    if (showing && dashboardCall.getAttribute('aria-pressed') === 'true') endDashboardCall();
  });

  function addChatLine(speaker, message) {
    const row = document.createElement('li');
    const label = document.createElement('strong');
    label.textContent = speaker;
    row.append(label, document.createTextNode(message));
    companionHistory.append(row);
    companionHistory.hidden = false;
    while (companionHistory.childElementCount > 20) companionHistory.firstElementChild.remove();
    companionHistory.scrollTop = companionHistory.scrollHeight;
  }

  byId('companion-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const message = companionInput.value.trim();
    if (!message) return;
    addChatLine('You', message);
    const demoGame = byId('game-details');
    const answer = /\b(game|quest|journey|build|objective)\b/i.test(message) && !demoGame.hidden
      ? `In this demo, you’re on ${byId('game-journey').textContent}. ${byId('game-objective').textContent} is your current objective.`
      : 'Your message arrived in the dashboard preview. Live answers will come from Core.';
    addChatLine('Alfador · Demo', answer);
    companionInput.value = '';
    companionInput.focus();
  });
  const connectionLabels = {
    connected: 'Connected',
    reconnecting: 'Reconnecting',
    unavailable: 'Unavailable',
  };

  function setConnection(id, state) {
    const connection = byId(id);
    connection.dataset.state = state;
    connection.textContent = connectionLabels[state];
  }

  byId('scenario').addEventListener('change', (event) => {
    const scenario = event.currentTarget.value;
    setConnection('server-a', scenario === 'site-unavailable' ? 'unavailable' : 'connected');
    setConnection('server-b', scenario === 'reconnecting' ? 'reconnecting' : 'connected');
    setConnection('mythic', scenario === 'unavailable' ? 'unavailable' : 'connected');
    byId('game-source').textContent = scenario === 'reconnecting' || scenario === 'unavailable'
      ? 'Simulated Core report · Last known'
      : 'Simulated Core report · Mythic';
    if (scenario === 'reconnecting') {
      stopExchange();
      setVoice('reconnecting');
    }
    else if (voice.value === 'reconnecting') setVoice('idle');
    renderAttention();
  });

  const handoff = {
    pending: ['Needs your review', 'Ry, the FFXIV contract is ready for review.'],
    approved: ['Approved', 'Got it. The demo contract is approved and ready to start.'],
    in_progress: ['In progress', 'Mythic is reviewing the demo contract now.'],
    completed: ['Completed', 'The demo receipt is in. The contract review is complete.'],
    failed: ['Failed', 'The demo review failed. You can reset it and try again.'],
  };
  const dialog = byId('handoff-dialog');
  const review = byId('review');
  const approve = byId('approve');
  const approveReview = byId('approve-review');
  const advance = byId('advance');
  const fail = byId('fail');
  const reset = byId('reset');
  const activity = byId('activity-list');
  const inbox = byId('inbox');
  const outbox = byId('outbox');
  const delivery = {
    pending: ['Waiting for your decision', 'Awaiting dispatch'],
    approved: ['Approved · queued for Mythic', 'Awaiting pickup'],
    in_progress: ['Dispatched · waiting for receipt', 'Review in progress'],
    completed: ['Completion receipt verified', 'Receipt sent to QuestLog'],
    failed: ['No completion receipt', 'Review failed'],
  };
  let decision = 'pending';
  let restoreFocus = review;

  const attentionDecision = {
    pending: ['QuestLog is waiting for your decision before sending it to Mythic.', 'Review handoff'],
    failed: ['Mythic’s review failed. QuestLog has no completion receipt.', 'View failed handoff'],
  };
  const attentionConnection = {
    reconnecting: ['Core is reconnecting', 'Alfador’s game context may be stale until Server B reconnects.'],
    unavailable: ['Mythic is unavailable', 'Desktop game observations are paused in this scenario.'],
    'site-unavailable': ['QuestLog is unavailable', 'Server A cannot receive handoff updates in this scenario.'],
  };
  function renderAttention() {
    const issue = attentionDecision[decision];
    const connection = attentionConnection[byId('scenario').value];
    const count = Number(Boolean(issue)) + Number(Boolean(connection));
    byId('attention-handoff').hidden = !issue;
    byId('attention-connection').hidden = !connection;
    byId('attention-clear').hidden = count !== 0;
    byId('attention-count').textContent = `${count} ${count === 1 ? 'item' : 'items'}`;
    if (issue) {
      byId('attention-handoff-detail').textContent = issue[0];
      byId('attention-review').textContent = issue[1];
    }
    if (connection) {
      byId('attention-device').textContent = connection[0];
      byId('attention-device-detail').textContent = connection[1];
    }
  }

  const attentionReview = byId('attention-review');
  function openReview(trigger) {
    restoreFocus = trigger;
    dialog.showModal();
  }
  attentionReview.addEventListener('click', () => {
    showDashboardView('overview');
    showMailbox(decision === 'failed');
    if (decision === 'pending') openReview(attentionReview);
    else outbox.focus();
  });
  byId('attention-status').addEventListener('click', () => byId('scenario').focus());

  function showMailbox(showOutbox) {
    inbox.setAttribute('aria-pressed', String(!showOutbox));
    outbox.setAttribute('aria-pressed', String(showOutbox));
    byId('inbox-panel').hidden = showOutbox;
    byId('outbox-panel').hidden = !showOutbox;
  }
  inbox.addEventListener('click', () => showMailbox(false));
  outbox.addEventListener('click', () => showMailbox(true));

  function recordActivity(title, detail) {
    const row = document.createElement('li');
    row.dataset.demoAction = '';
    const glyph = document.createElement('span');
    glyph.setAttribute('aria-hidden', 'true');
    glyph.textContent = '◇';
    const body = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = title;
    const description = document.createElement('p');
    description.textContent = detail;
    body.append(name, description);
    const when = document.createElement('time');
    when.dateTime = new Date().toISOString();
    when.textContent = 'Just now';
    row.append(glyph, body, when);
    activity.prepend(row);
  }

  function setDecision(state) {
    decision = state;
    const status = byId('decision-status');
    status.dataset.state = state;
    status.textContent = handoff[state][0];
    const [questlog, mythic] = delivery[state];
    byId('flow-questlog').textContent = questlog;
    byId('flow-mythic').textContent = mythic;
    if (exchangeTimer) {
      stopExchange();
      setVoice('idle');
    }
    latestMessage.textContent = handoff[state][1];
    approve.hidden = state !== 'pending';
    approveReview.hidden = state !== 'pending';
    byId('demo-actions').hidden = state === 'pending';
    advance.hidden = state !== 'approved' && state !== 'in_progress';
    advance.textContent = state === 'approved' ? 'Start demo work' : 'Verify demo receipt';
    fail.hidden = state !== 'in_progress';
    renderAttention();
  }

  function approveDemo() {
    if (decision !== 'pending') return;
    setDecision('approved');
    recordActivity('Demo handoff approved', 'FFXIV Companion read contract');
    if (dialog.open) {
      restoreFocus = advance;
      dialog.close();
    }
    advance.focus();
  }

  review.addEventListener('click', () => openReview(review));
  byId('close-review').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => restoreFocus.focus());
  approve.addEventListener('click', approveDemo);
  approveReview.addEventListener('click', approveDemo);

  advance.addEventListener('click', () => {
    if (decision === 'approved') {
      setDecision('in_progress');
      recordActivity('Demo review started', 'Mythic');
    } else if (decision === 'in_progress') {
      setDecision('completed');
      recordActivity('Demo receipt verified', 'Mythic → QuestLog');
      reset.focus();
    }
  });

  fail.addEventListener('click', () => {
    if (decision !== 'in_progress') return;
    setDecision('failed');
    recordActivity('Demo review failed', 'No completion receipt');
    reset.focus();
  });

  reset.addEventListener('click', () => {
    setDecision('pending');
    activity.querySelectorAll('[data-demo-action]').forEach((row) => row.remove());
    approve.focus();
  });

  const games = {
    ffxiv: {
      title: 'Final Fantasy XIV',
      emblem: '✧',
      character: 'Aren Moonsong',
      level: 'Red Mage · Level 92',
      zone: 'Kozama’uka',
      journey: 'Evercold Prep',
      achievements: '2 of 3 pinned goals',
      build: 'Red Mage · Casting gear',
      observations: 'Quest journal · 1 active quest',
      objective: 'Molting Season · Step 13',
      next: 'Pick up an Aether Current quest to work toward flight.',
    },
    err: {
      title: 'Elden Ring Reforged',
      emblem: '♢',
      character: 'The Tarnished',
      level: 'Spellblade · Level 60',
      zone: 'Liurnia of the Lakes',
      journey: 'Reforged Journey',
      achievements: '2 of 5 boss goals',
      build: 'Spellblade · Wing of Astel',
      observations: 'Journey telemetry · 2 bosses cleared',
      objective: 'Reach the next Site of Grace',
      next: 'Review your spells and talismans before the next boss.',
    },
  };

  byId('game').addEventListener('change', (event) => {
    const edition = event.currentTarget.value;
    const game = games[edition];
    byId('overlay-game').textContent = game ? 'Game: ' + game.title : 'Game: None';
    const banner = byId('game-banner');
    banner.dataset.game = edition;
    banner.hidden = !game;
    byId('game-details').hidden = !game;
    byId('game-empty').hidden = Boolean(game);
    if (!game) return;
    byId('detected-game-name').textContent = game.title;
    for (const field of ['emblem', 'character', 'level', 'zone', 'journey', 'achievements', 'build', 'observations', 'objective', 'next']) {
      byId('game-' + field).textContent = game[field];
    }
  });

  const reports = {
    7: {
      views: [2900, 3410, 3050, 3830, 3270, 4030, 4370],
      hours: [70, 82.4, 73, 96, 84, 96, 111],
      earnings: [9.35, 11.44, 10.13, 11.76, 11.26, 14.12, 16.30],
      labels: ['Nov 26', 'Nov 27', 'Nov 28', 'Nov 29', 'Nov 30', 'Dec 1', 'Dec 2'],
      from: 'Nov 26', to: 'Dec 2', unit: 'Daily',
    },
    28: {
      views: [23500, 26680, 22240, 24860],
      hours: [586.2, 651.8, 551.2, 612.4],
      earnings: [76.84, 87.12, 70.10, 84.36],
      labels: ['Nov 5–11', 'Nov 12–18', 'Nov 19–25', 'Nov 26–Dec 2'],
      from: 'Nov 5', to: 'Dec 2', unit: 'Weekly',
    },
  };
  const period = byId('period');
  const metric = byId('chart-metric');
  const canvas = byId('chart');
  const number = new Intl.NumberFormat('en-US');
  const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
  const formatMetric = {
    views: (value) => number.format(value),
    hours: (value) => number.format(value) + ' hrs',
    earnings: (value) => currency.format(value),
  };

  function drawChart() {
    paintChart(canvas, reports[period.value][metric.value]);
  }

  function paintChart(canvas, series) {
    const context = canvas.getContext('2d');
    if (!context) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.scale(scale, scale);
    const floor = height - 8;
    const max = Math.max(1, ...series) * 1.12;
    const available = floor - 8;
    const points = series.map((value, index) => [
      6 + index * (width - 12) / Math.max(1, series.length - 1),
      floor - (value / max) * available,
    ]);

    context.strokeStyle = '#634975';
    for (const fraction of [0, 1 / 3, 2 / 3, 1]) {
      const y = floor - fraction * available;
      context.beginPath();
      context.moveTo(3, y);
      context.lineTo(width - 3, y);
      context.stroke();
    }

    const fill = context.createLinearGradient(0, 0, 0, floor);
    fill.addColorStop(0, '#ba72ec88');
    fill.addColorStop(1, '#8b42c306');
    context.beginPath();
    context.moveTo(points[0][0], floor);
    for (const [x, y] of points) context.lineTo(x, y);
    context.lineTo(points.at(-1)[0], floor);
    context.closePath();
    context.fillStyle = fill;
    context.fill();

    context.beginPath();
    for (const [index, [x, y]] of points.entries()) {
      if (index === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
    }
    context.strokeStyle = '#db9aff';
    context.lineWidth = 2;
    context.stroke();
    context.fillStyle = '#f0c9ff';
    for (const [x, y] of points) {
      context.beginPath();
      context.arc(x, y, 2.6, 0, Math.PI * 2);
      context.fill();
    }
  }

  function showReport() {
    const report = reports[period.value];
    const total = (series) => series.reduce((sum, value) => sum + value, 0);
    byId('views').textContent = formatMetric.views(total(report.views));
    byId('watch-time').textContent = formatMetric.hours(total(report.hours));
    byId('earnings').textContent = formatMetric.earnings(total(report.earnings));
    const name = metric.selectedOptions[0].textContent;
    byId('account-period').textContent = report.from + '–' + report.to;
    byId('chart-caption').textContent = report.unit + ' ' + name.toLowerCase() + ' · ' + report.from + '–' + report.to;
    canvas.setAttribute('aria-label', report.unit + ' demo ' + name.toLowerCase() + ' from ' + report.from + ' to ' + report.to);
    byId('chart-data-label').textContent = name;
    byId('chart-data').replaceChildren(...report[metric.value].map((value, index) => {
      const row = document.createElement('tr');
      const label = document.createElement('th');
      const cell = document.createElement('td');
      label.scope = 'row';
      label.textContent = report.labels[index];
      cell.textContent = formatMetric[metric.value](value);
      row.append(label, cell);
      return row;
    }));
    drawChart();
  }

  period.addEventListener('change', showReport);
  metric.addEventListener('change', showReport);
  new ResizeObserver(drawChart).observe(canvas);
  showReport();

  setupPersonalTools();

  const playlist = byId('playlist');
  const playlists = {
    focus: ['Quiet Lanterns', 'After Hours', 'Violet Haze'],
    play: ['The Seventh Gate', 'Lantern Run', 'Aether at Dawn'],
  };
  function showPlaylist() {
    byId('overview-playlist').textContent = playlist.selectedOptions[0].textContent;
    byId('playlist-tracks').replaceChildren(...playlists[playlist.value].map((title) => {
      const row = document.createElement('li');
      row.textContent = title;
      return row;
    }));
  }
  playlist.addEventListener('change', showPlaylist);
  showPlaylist();

  setupSecurityWatch();

  function setupLiveReport() {
    const chart = byId('youtube-live-chart');
    if (!chart) return;
    const metric = byId('youtube-live-metric');
    const rows = Array.from(byId('youtube-live-data').rows);
    function draw() {
      const column = Number(metric.value);
      const series = rows.map((row) => Number(row.cells[column].textContent.replace(/[^.0-9-]/g, '')));
      const name = metric.selectedOptions[0].textContent;
      chart.setAttribute('aria-label', 'Daily YouTube ' + name.toLowerCase());
      paintChart(chart, series);
    }
    metric.addEventListener('change', draw);
    new ResizeObserver(draw).observe(chart);
    draw();
  }

  function setupPersonalTools() {
    const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
    const watchForm = byId('watch-form');
    const watchInput = byId('watch-ticker');
    const watchlist = byId('watchlist');
    const watchStatus = byId('watch-status');
    const symbols = new Set();
    const overviewTickers = byId('overview-tickers');
    function updateOverviewTickers() {
      overviewTickers.hidden = symbols.size === 0;
      byId('overview-no-tickers').hidden = symbols.size > 0;
      overviewTickers.replaceChildren(...Array.from(symbols, (symbol) => {
        const item = document.createElement('li');
        item.textContent = symbol;
        return item;
      }));
    }
    watchForm.addEventListener('submit', (event) => {
      event.preventDefault();
      const symbol = watchInput.value.trim().toUpperCase();
      if (!/^[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?$/.test(symbol)) {
        watchStatus.textContent = 'Enter a ticker such as MSFT or BRK.B.';
        return;
      }
      if (symbols.has(symbol) || symbols.size >= 20) {
        watchStatus.textContent = symbols.has(symbol) ? `${symbol} is already listed.` : 'The watchlist holds up to 20 tickers.';
        return;
      }
      symbols.add(symbol);
      updateOverviewTickers();
      const row = document.createElement('li');
      const name = document.createElement('strong');
      name.textContent = symbol;
      const status = document.createElement('span');
      status.textContent = 'Quote unavailable';
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'button subtle';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', `Remove ${symbol}`);
      remove.addEventListener('click', () => {
        symbols.delete(symbol);
        updateOverviewTickers();
        row.remove();
        watchStatus.textContent = `Removed ${symbol}.`;
        watchInput.focus();
      });
      row.append(name, status, remove);
      watchlist.append(row);
      watchInput.value = '';
      watchStatus.textContent = `Added ${symbol}. Live quotes are disconnected.`;
    });

    byId('trip-form').addEventListener('submit', (event) => {
      event.preventDefault();
      const name = byId('trip-name').value.trim();
      if (!name) return;
      const target = byId('trip-target').valueAsNumber;
      const saved = byId('trip-saved').valueAsNumber;
      const progress = byId('trip-progress');
      progress.max = target;
      progress.value = Math.min(saved, target);
      const summary = `${name} · ${currency.format(saved)} / ${currency.format(target)}`;
      byId('trip-summary').textContent = summary;
      byId('overview-trip').textContent = summary;
    });

  }

  function setupSecurityWatch() {
    const catalogNode = byId('dashboard-security-catalog');
    if (!catalogNode) return;
    const catalog = JSON.parse(catalogNode.textContent);
    const topics = Array.from(byId('security-topics').querySelectorAll('input'));
    const customProducts = new Map();
    const sources = {
      kev: ['CISA KEV', 'https://github.com/CISAGov/kev-data'],
      django: ['Django bulletin', 'https://www.djangoproject.com/weblog/2026/dec/02/security-releases/'],
      python: ['Python release notes', 'https://www.python.org/downloads/release/python-31118/'],
      postgres: ['PostgreSQL bulletin', 'https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/'],
      mariadb: ['MariaDB security fixes', 'https://mariadb.com/docs/server/security/cve/community-server'],
    };
    const exploited = byId('security-exploited');
    const advisorySearch = byId('security-search');
    const newProduct = byId('security-product');
    const customList = byId('security-custom');
    const moreAdvisories = byId('security-more');
    const watchKey = 'alfador.preview.security-watch.v1';
    const pageSize = 30;
    let advisoryLimit = pageSize;

    const words = (value) => value.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const includesWords = (haystack, needle) => (' ' + haystack + ' ').includes(' ' + needle + ' ');
    const records = catalog.rows.map(([id, vendor, product, date, source]) => {
      const vendorName = words(vendor);
      const productName = words(product);
      return { id, vendor, product, date, source, vendorName, productName };
    });

    function followsTopic(record, topic) {
      const { vendorName, productName } = record;
      if (topic === 'python') return includesWords(productName, 'python') || includesWords(productName, 'cpython');
      if (topic === 'linux') return vendorName === 'linux' || includesWords(productName, 'linux');
      if (topic === 'windows') return vendorName === 'microsoft' && includesWords(productName, 'windows');
      return includesWords(productName, topic);
    }

    function advisoryRow(record, compact) {
      const row = document.createElement('li');
      const link = document.createElement('a');
      link.href = 'https://www.cve.org/CVERecord?id=' + encodeURIComponent(record.id);
      link.textContent = record.id;
      const product = document.createElement('strong');
      product.textContent = record.vendorName === 'linux' && record.productName === 'kernel'
        ? 'Linux kernel' : record.product;
      row.append(link, product);
      if (!compact) {
        const meta = document.createElement('span');
        const source = document.createElement('a');
        const [label, url] = sources[record.source];
        source.href = url;
        source.textContent = label;
        meta.append(document.createTextNode(
          (record.source === 'kev' ? 'Added to KEV ' : 'Published ') + record.date + ' · ',
        ), source);
        row.append(meta);
      }
      return row;
    }

    function renderAdvisories() {
      const selected = topics.filter((input) => input.checked).map((input) => input.value);
      const customKeys = Array.from(customProducts.keys());
      const matches = customKeys.concat(selected).map((topic) => {
        const isCustom = customProducts.has(topic);
        return records.filter((record) => (!exploited.checked || record.source === 'kev') &&
          (isCustom ? includesWords(record.productName, topic) || includesWords(record.vendorName, topic) : followsTopic(record, topic)));
      });
      const matchingIds = new Set(matches.flat().map((record) => record.id));
      const latestPerProduct = Array.from(new Map(matches.filter((rows) => rows.length).map(([row]) => [row.id, row])).values());
      byId('security-overview-records').replaceChildren(...latestPerProduct.slice(0, 5).map((record) => advisoryRow(record, true)));
      byId('security-overview-status').textContent = matchingIds.size
        ? `${matchingIds.size} product matches · Check installed versions`
        : 'No matches in the current snapshot.';
      const query = advisorySearch.value.trim().toLowerCase();
      const visible = records.filter((record) => matchingIds.has(record.id) &&
        [record.id, record.vendor, record.product].some((field) => field.toLowerCase().includes(query)));
      byId('security-records').replaceChildren(...visible.slice(0, advisoryLimit).map((record) => advisoryRow(record, false)));
      byId('security-status').textContent = visible.length
        ? `Showing ${Math.min(advisoryLimit, visible.length)} of ${visible.length} matched advisories`
        : 'No matching advisories in this snapshot.';
      moreAdvisories.hidden = visible.length <= advisoryLimit;
    }

    function rememberSecurityWatch() {
      try {
        sessionStorage.setItem(watchKey, JSON.stringify({
          topics: topics.filter((input) => input.checked).map((input) => input.value),
          products: Array.from(customProducts.values()),
          exploited: exploited.checked,
        }));
      } catch {
        // The private preview still works when browser storage is disabled.
      }
      advisoryLimit = pageSize;
      renderAdvisories();
    }

    function addWatchedProduct(name) {
      const key = words(name);
      if (key.length < 2 || name.length > 40 || customProducts.has(key) || topics.some((input) => input.value === key)) return false;
      customProducts.set(key, name);
      const row = document.createElement('li');
      const remove = document.createElement('button');
      remove.className = 'button subtle';
      remove.type = 'button';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove ' + name);
      remove.addEventListener('click', () => {
        customProducts.delete(key);
        row.remove();
        customList.hidden = !customProducts.size;
        byId('security-custom-note').textContent = 'Stopped following ' + name + '.';
        newProduct.focus();
        rememberSecurityWatch();
      });
      row.append(document.createTextNode(name), remove);
      customList.append(row);
      customList.hidden = false;
      return true;
    }

    try {
      const saved = JSON.parse(sessionStorage.getItem(watchKey));
      if (saved && Array.isArray(saved.topics) && Array.isArray(saved.products)) {
        topics.forEach((input) => { input.checked = saved.topics.includes(input.value); });
        for (const name of saved.products.slice(0, 12)) {
          if (typeof name === 'string') addWatchedProduct(name);
        }
        exploited.checked = saved.exploited === true;
      }
    } catch {
      // Use the defaults when storage is blocked or the saved value is invalid.
    }
    byId('security-topics').addEventListener('change', rememberSecurityWatch);
    exploited.addEventListener('change', rememberSecurityWatch);
    advisorySearch.addEventListener('input', () => {
      advisoryLimit = pageSize;
      renderAdvisories();
    });
    moreAdvisories.addEventListener('click', () => {
      advisoryLimit += pageSize;
      renderAdvisories();
    });
    byId('security-product-form').addEventListener('submit', (event) => {
      event.preventDefault();
      const name = newProduct.value.trim();
      const note = byId('security-custom-note');
      if (customProducts.size >= 12) {
        note.textContent = 'Follow up to 12 additional products.';
      } else if (addWatchedProduct(name)) {
        note.textContent = 'Following ' + name + '.';
        newProduct.value = '';
        rememberSecurityWatch();
      } else {
        note.textContent = 'Enter a new product name, or select it from the choices above.';
      }
    });
    renderAdvisories();
  }
})();
