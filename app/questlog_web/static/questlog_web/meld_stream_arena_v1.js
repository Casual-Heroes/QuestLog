/* QuestLog Stream Arena adapter for Meld Studio.
 *
 * Replace the original overlay's STATE TRACKING / FIREHOSE controller with
 * this file. Meld reports intent; signed Twitch EventSub data makes the
 * authoritative combat decision on QuestLog.
 */
(function () {
  "use strict";

  if (window.__QUESTLOG_STREAM_ARENA_ADAPTER_ACTIVE__) return;
  window.__QUESTLOG_STREAM_ARENA_ADAPTER_ACTIVE__ = true;

  const supplied = window.QUESTLOG_ARENA_CONFIG || {};
  const queryMode = new URLSearchParams(window.location.search).get("mode");
  const requestedMode = String(supplied.mode || queryMode || "souls").toLowerCase();
  const rewardsOnly = Boolean(supplied.rewardsOnly);
  const requestedLayout = String(supplied.rewardLayout || "safe").toLowerCase();
  const requestedAnchor = String(supplied.rewardAnchor || "left").toLowerCase();
  const requestedOrientation = String(supplied.rewardOrientation || "landscape").toLowerCase();
  const requestedDuration = Number(supplied.rewardDurationMs || 0);
  const config = {
    apiBase: String(supplied.apiBase || "https://questlog.casual-heroes.com").replace(/\/$/, ""),
    sessionId: String(supplied.sessionId || ""),
    ingestToken: String(supplied.ingestToken || ""),
    pollMs: Math.max(rewardsOnly ? 2000 : 1100, Number(supplied.pollMs || 900)),
    rewardsOnly,
    renderRewards: Boolean(supplied.renderRewards),
    startAtLatest: Boolean(supplied.startAtLatest),
    demoEffect: String(supplied.demoEffect || "").replace(/[^a-z0-9_]/gi, ""),
    demoName: String(supplied.demoName || "YOUR NAME HERE").slice(0, 100),
    rewardLayout: requestedLayout === "cinematic" ? "cinematic" : "safe",
    rewardAnchor: requestedAnchor === "right" ? "right" : "left",
    rewardOrientation: requestedOrientation === "portrait" ? "portrait" : "landscape",
    rewardDurationMs: Number.isFinite(requestedDuration) && requestedDuration > 0
      ? Math.max(4000, Math.min(20000, requestedDuration))
      : 0,
    mode: requestedMode === "horror" ? "horror" : "souls",
  };
  const portraitViewportMismatch = (
    config.rewardOrientation === "portrait" && window.innerWidth > window.innerHeight
  );
  if (portraitViewportMismatch) {
    document.documentElement.classList.add("ql-portrait-viewport-mismatch");
  }
  const apiRoot = `${config.apiBase}/api/stream/v1/sessions/${encodeURIComponent(config.sessionId)}`;
  const allowedCommands = /^(?:!(?:qlping|join|j|revive|attack|hit|slash|strike|cast|spell|magic|fire|roll|dodge|profile|inventory|inv|gear|runes|heropoints|points|shop|store|blacksmith|boss|spawnboss|scare|hunt|ritual|sanity|flashlight)|!spawn(?:\s+[a-z0-9_-]{1,80})?)$/i;

  const byId = (id) => document.getElementById(id);
  const card = byId("encounter-card");
  const tierBadge = byId("tierBadge");
  const tierIcon = byId("tierIcon");
  const tierText = byId("tierText");
  const timerText = byId("timerText");
  const enemyAvatar = byId("enemyAvatar");
  const enemySub = byId("enemySub");
  const enemyName = byId("enemyName");
  const hpText = byId("hpText");
  const hpLag = byId("hpLag");
  const hpFill = byId("hpFill");
  const telegraphBar = byId("telegraphBar");
  const actionFeed = byId("actionFeed");
  const rewardText = byId("runeRewardText");
  const resultOverlay = byId("resultOverlay");
  const resultTitle = byId("resultTitle");
  const resultReward = byId("resultReward");
  const resultMvp = byId("resultMvp");

  const bootedAt = Math.floor(Date.now() / 1000);
  const cursorStorageKey = `questlog-arena-cursor:${config.sessionId}:${config.rewardsOnly ? "rewards" : "encounter"}`;

  function readStoredCursor() {
    if (!config.startAtLatest) return null;
    try {
      const stored = window.localStorage.getItem(cursorStorageKey);
      if (stored === null) return null;
      const value = Number(stored);
      return Number.isSafeInteger(value) && value >= 0 ? value : null;
    } catch (error) {
      return null;
    }
  }

  function rememberCursor(value) {
    if (!config.startAtLatest || !Number.isSafeInteger(value) || value < 0) return;
    try {
      window.localStorage.setItem(cursorStorageKey, String(value));
    } catch (error) {
      // Some browser-source privacy modes disable storage. Polling still works.
    }
  }

  const storedCursor = readStoredCursor();
  let cursor = storedCursor === null ? 0 : storedCursor;
  let encounter = null;
  let clockTimer = null;
  let stopped = false;
  let modeActive = false;
  let cursorInitialized = !config.startAtLatest || storedCursor !== null;

  function applyActiveMode(activeMode) {
    modeActive = String(activeMode || "").toLowerCase() === config.mode;
    document.documentElement.dataset.questlogArenaMode = config.mode;
    document.documentElement.dataset.questlogArenaModeActive = modeActive ? "true" : "false";
    if (!modeActive) {
      encounter = null;
      if (clockTimer) clearInterval(clockTimer);
      if (card) card.classList.remove("active");
      if (resultOverlay) resultOverlay.classList.remove("active");
      if (telegraphBar) telegraphBar.classList.remove("active");
    }
    return modeActive;
  }

  function makeSpan(className, value) {
    const node = document.createElement("span");
    node.className = className;
    node.textContent = String(value || "");
    return node;
  }

  function logFeed(user, action, damage) {
    if (!actionFeed) return;
    const line = document.createElement("div");
    line.className = "feed-line";
    line.appendChild(makeSpan("feed-user", user));
    line.appendChild(document.createTextNode(" "));
    line.appendChild(makeSpan("feed-action", action));
    if (Number.isFinite(damage) && damage > 0) {
      line.appendChild(document.createTextNode(" "));
      line.appendChild(makeSpan("feed-dmg", `-${damage} HP`));
    }
    actionFeed.prepend(line);
    while (actionFeed.children.length > 3) actionFeed.lastChild.remove();
  }

  function ensureRewardStyles() {
    if (byId("questlog-reward-effect-styles")) return;
    const style = document.createElement("style");
    style.id = "questlog-reward-effect-styles";
    style.textContent = `
      .ql-reward-effect{--ql-primary:#f59e0b;--ql-secondary:#fde68a;--ql-shadow:#7c2d12;position:fixed;inset:0;z-index:2147483000;pointer-events:none;overflow:hidden;isolation:isolate;color:var(--ql-secondary);font-family:Arial,sans-serif;animation:ql-scene-life var(--ql-duration) ease both}
      .ql-reward-effect::before{content:"";position:absolute;inset:0;z-index:-3;background:radial-gradient(circle at 50% 48%,color-mix(in srgb,var(--ql-primary) 25%,transparent),rgba(0,0,0,.08) 48%,rgba(0,0,0,.8));animation:ql-backdrop-in 1.3s ease both}
      .ql-reward-effect::after{content:"";position:absolute;inset:-5%;z-index:8;border:clamp(12px,2vw,42px) solid rgba(0,0,0,.38);box-shadow:inset 0 0 4vw rgba(0,0,0,.72);animation:ql-vignette 1.2s ease both}
      .ql-reward-stage{position:absolute;inset:0;overflow:hidden}
      .ql-reward-world{position:absolute;inset:0;overflow:hidden;perspective:900px}
      .ql-reward-world::before,.ql-reward-world::after{content:"";position:absolute;left:0;width:100%;height:2%;z-index:20;background:rgba(2,2,3,.85);box-shadow:0 0 12px rgba(0,0,0,.7);animation:ql-cinema-bars var(--ql-duration) ease both}
      .ql-reward-world::before{top:0}.ql-reward-world::after{bottom:0}
      .ql-reward-panel{position:absolute;z-index:30;left:50%;bottom:4.8%;width:min(1080px,88vw);min-height:clamp(160px,18vw,218px);box-sizing:border-box;padding:clamp(18px,2.2vw,30px) clamp(82px,9vw,142px);border:1px solid color-mix(in srgb,var(--ql-primary) 78%,white);background:linear-gradient(115deg,rgba(2,3,7,.97),rgba(15,13,20,.94) 42%,rgba(4,4,9,.97));box-shadow:0 0 0 1px rgba(255,255,255,.08) inset,0 0 0 4px rgba(0,0,0,.52),0 18px 60px rgba(0,0,0,.65),0 0 52px color-mix(in srgb,var(--ql-primary) 32%,transparent);text-align:center;clip-path:polygon(22px 0,calc(100% - 22px) 0,100% 22px,100% calc(100% - 22px),calc(100% - 22px) 100%,22px 100%,0 calc(100% - 22px),0 22px);transform:translate(-50%,45px);animation:ql-title-reveal var(--ql-duration) cubic-bezier(.16,1,.3,1) both}
      .ql-reward-panel::before{content:"";position:absolute;z-index:-1;inset:7px;border:1px solid color-mix(in srgb,var(--ql-primary) 38%,transparent);clip-path:inherit}
      .ql-reward-panel::after{content:"";position:absolute;z-index:5;top:0;bottom:0;left:-35%;width:24%;background:linear-gradient(90deg,transparent,rgba(255,255,255,.16),transparent);transform:skewX(-18deg);animation:ql-plaque-scan var(--ql-duration) ease-in-out both}
      .ql-reward-crest{position:absolute;z-index:3;left:clamp(18px,3vw,42px);top:50%;display:grid;width:clamp(52px,6.6vw,82px);height:clamp(52px,6.6vw,82px);overflow:visible;place-items:center;border:1px solid var(--ql-secondary);border-radius:50%;background:radial-gradient(circle,rgba(255,255,255,.12),rgba(4,4,8,.96) 63%);box-shadow:0 0 0 5px rgba(0,0,0,.45),0 0 0 6px color-mix(in srgb,var(--ql-primary) 42%,transparent),0 0 28px color-mix(in srgb,var(--ql-primary) 48%,transparent);font:900 clamp(20px,3vw,39px)/1 Georgia,serif;color:#fff;text-shadow:0 0 12px var(--ql-primary);transform:translateY(-50%);animation:ql-crest-reveal var(--ql-duration) cubic-bezier(.16,1,.3,1) both}
      .ql-reward-crest::before,.ql-reward-crest::after{content:"";position:absolute;width:40%;height:1px;top:50%;background:linear-gradient(90deg,transparent,var(--ql-primary))}.ql-reward-crest::before{right:112%}.ql-reward-crest::after{left:112%;transform:scaleX(-1)}
      .ql-reward-avatar{position:absolute;z-index:2;inset:0;display:block;width:100%;height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;border-radius:50%;object-fit:cover;object-position:50% 50%;background:#08090e}
      .ql-reward-meta{display:flex;align-items:center;justify-content:center;gap:8px;margin-bottom:6px;font:900 clamp(11px,1vw,14px)/1 Arial,sans-serif;letter-spacing:.18em;text-transform:uppercase}
      .ql-reward-role{color:var(--ql-primary)}
      .ql-reward-hero{display:block;max-width:100%;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font:900 clamp(27px,4vw,62px)/.96 Georgia,serif;letter-spacing:.045em;text-transform:uppercase;color:#fff;background:linear-gradient(105deg,#fff 4%,var(--ql-secondary) 35%,#fff 49%,var(--ql-primary) 62%,#fff 92%);background-size:240% 100%;background-clip:text;-webkit-background-clip:text;-webkit-text-fill-color:transparent;filter:drop-shadow(0 3px 3px #000) drop-shadow(0 0 12px color-mix(in srgb,var(--ql-primary) 38%,transparent));animation:ql-hero-name var(--ql-duration) cubic-bezier(.16,1,.3,1) both,ql-title-glint 2.8s linear 2s infinite}
      .ql-reward-deed{display:block;margin-top:7px;font:900 clamp(12px,1.15vw,16px)/1 Arial,sans-serif;letter-spacing:.22em;text-transform:uppercase;color:var(--ql-primary);animation:ql-deed-reveal var(--ql-duration) ease both}
      .ql-reward-title{display:block;margin-top:5px;font:900 clamp(18px,2.1vw,30px)/1 Georgia,serif;letter-spacing:.1em;text-transform:uppercase;color:#fff;text-shadow:0 2px 8px #000;animation:ql-invocation-name var(--ql-duration) ease both}
      .ql-reward-tagline{display:block;margin-top:8px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font:italic 700 clamp(12px,1.15vw,16px)/1.3 Georgia,serif;letter-spacing:.025em;color:color-mix(in srgb,var(--ql-secondary) 88%,white)}
      .ql-reward-sub{position:absolute;right:clamp(16px,2.8vw,38px);top:50%;display:flex;width:clamp(62px,6.5vw,88px);flex-direction:column;gap:6px;transform:translateY(-50%);font:900 clamp(10px,.9vw,12px)/1.25 Arial,sans-serif;letter-spacing:.1em;text-transform:uppercase;color:rgba(255,255,255,.7)}
      .ql-reward-cost{font-size:clamp(12px,1vw,15px);color:var(--ql-secondary)}
      .ql-rarity-legendary .ql-reward-panel,.ql-rarity-mythic .ql-reward-panel,.ql-rarity-relic .ql-reward-panel{border-width:2px}.ql-rarity-relic .ql-reward-hero{filter:drop-shadow(0 3px 3px #000) drop-shadow(0 0 20px var(--ql-primary))}.ql-rarity-relic .ql-reward-crest{box-shadow:0 0 0 5px rgba(0,0,0,.55),0 0 0 7px var(--ql-primary),0 0 42px var(--ql-primary)}
      .ql-layout-safe::before{display:none}.ql-layout-safe::after{display:none}.ql-layout-safe .ql-reward-world::before,.ql-layout-safe .ql-reward-world::after{display:none}.ql-layout-safe .ql-reward-particle{display:none}
      .ql-layout-safe .ql-reward-world{inset:3% auto auto 1.5%;width:min(800px,46vw);height:min(650px,61vh);background:transparent!important;animation:none!important;filter:drop-shadow(0 14px 24px rgba(0,0,0,.52))}
      .ql-layout-safe.ql-anchor-right .ql-reward-world{right:1.5%;left:auto}.ql-layout-safe .ql-reward-flash{right:auto;width:49vw}.ql-layout-safe.ql-anchor-right .ql-reward-flash{right:0;left:auto}
      .ql-layout-safe .ql-reward-panel{right:auto;top:57%;bottom:auto;left:2.5%;width:min(760px,49vw);min-height:160px;padding:20px clamp(72px,7vw,112px);transform:none;animation:ql-safe-panel-reveal var(--ql-duration) cubic-bezier(.16,1,.3,1) both}
      .ql-layout-safe.ql-anchor-right .ql-reward-panel{right:2.5%;left:auto}.ql-layout-safe .ql-reward-hero{font-size:clamp(28px,3.35vw,50px)}.ql-layout-safe .ql-reward-title{font-size:clamp(18px,1.75vw,25px)}.ql-layout-safe .ql-reward-tagline{font-size:clamp(12px,1vw,15px)}
      .ql-reward-particle{position:absolute;z-index:12;left:var(--x);top:-12%;font-size:var(--size);line-height:1;color:var(--ql-secondary);filter:drop-shadow(0 0 8px var(--ql-primary));opacity:0}
      .ql-reward-flash{position:absolute;inset:0;z-index:10;background:radial-gradient(circle at 50% 52%,rgba(255,255,255,.78),color-mix(in srgb,var(--ql-primary) 38%,transparent) 18%,transparent 52%);mix-blend-mode:screen;opacity:0;animation:ql-impact-flash var(--ql-duration) ease-out both}
      .ql-particle-fall{animation:ql-fall var(--travel) linear var(--delay) infinite}.ql-particle-rise{top:auto;bottom:-12%;animation:ql-rise var(--travel) ease-out var(--delay) infinite}.ql-particle-drift{animation:ql-drift var(--travel) ease-in-out var(--delay) infinite}.ql-particle-flight{top:var(--y);animation:ql-flight var(--travel) linear var(--delay) infinite}
      .ql-fx-orb,.ql-fx-sigil,.ql-fx-sword,.ql-fx-bell,.ql-fx-eye,.ql-fx-chest,.ql-fx-tree,.ql-fx-dragon,.ql-fx-banner,.ql-fx-rift,.ql-fx-ground,.ql-fx-lightning{display:none;position:absolute;z-index:4}
      .ql-fx-ring{display:none;position:absolute;z-index:3;left:50%;top:44%;width:18vmin;height:18vmin;border:2px solid var(--ql-primary);border-radius:50%;box-shadow:0 0 26px var(--ql-primary);opacity:0;animation:ql-ring 3s ease-out calc(var(--ring) * .65s) infinite}

      .ql-effect-emberwake{--ql-primary:#ff7a18;--ql-secondary:#ffe0a3;--ql-shadow:#7f1d1d}.ql-effect-emberwake::before{background:radial-gradient(ellipse at 50% 78%,rgba(255,90,0,.55),transparent 30%),linear-gradient(rgba(18,4,0,.18),rgba(30,6,0,.74))}.ql-effect-emberwake .ql-fx-sword{display:block;left:50%;top:12%;width:2.2vmin;height:49vmin;border-radius:80% 80% 8% 8%;background:linear-gradient(90deg,#582b16,#fff3c4 45%,#a84316 58%,#25100b);box-shadow:0 0 18px #ff6b00;transform:translateX(-50%) rotate(4deg);animation:ql-sword-drop 1.2s cubic-bezier(.2,.8,.2,1) both}.ql-effect-emberwake .ql-fx-sword::before{content:"";position:absolute;left:50%;top:80%;width:13vmin;height:1.7vmin;background:linear-gradient(90deg,#3b1608,#ffc15a,#3b1608);transform:translateX(-50%);box-shadow:0 0 14px #ff7a18}.ql-effect-emberwake .ql-fx-ground{display:block;left:50%;bottom:17%;width:60vmin;height:16vmin;border-radius:50%;background:radial-gradient(ellipse,#fff7ae 0 3%,#ff8a00 8%,#c22c08 23%,rgba(80,8,0,.5) 42%,transparent 68%);filter:blur(2px);transform:translateX(-50%);animation:ql-fire-breathe .8s ease-in-out infinite alternate}

      .ql-effect-wraithbell{--ql-primary:#38bdf8;--ql-secondary:#d9f5ff;--ql-shadow:#075985}.ql-effect-wraithbell::before{background:radial-gradient(circle at 50% 40%,rgba(14,165,233,.28),transparent 31%),linear-gradient(rgba(0,10,25,.25),rgba(0,0,8,.76))}.ql-effect-wraithbell .ql-fx-bell{display:block;left:50%;top:16%;width:20vmin;height:22vmin;border:clamp(2px,.45vmin,6px) solid #bdefff;border-top-width:1.5vmin;border-radius:48% 48% 18% 18%;background:linear-gradient(90deg,rgba(14,116,144,.18),rgba(224,242,254,.36),rgba(14,116,144,.12));box-shadow:0 0 50px #38bdf8,inset 0 0 35px #38bdf8;transform:translateX(-50%);animation:ql-bell-swing 2.5s ease-in-out infinite}.ql-effect-wraithbell .ql-fx-bell::after{content:"";position:absolute;left:50%;bottom:-3.5vmin;width:3.5vmin;height:3.5vmin;border-radius:50%;background:#e0f2fe;box-shadow:0 0 22px #7dd3fc;transform:translateX(-50%)}.ql-effect-wraithbell .ql-fx-ring{display:block}

      .ql-effect-solar_ascension{--ql-primary:#facc15;--ql-secondary:#fff7b2;--ql-shadow:#a16207}.ql-effect-solar_ascension::before{background:linear-gradient(to top,rgba(234,88,12,.38),transparent 48%),radial-gradient(circle at 50% 39%,rgba(255,225,80,.48),transparent 23%),rgba(30,15,0,.24)}.ql-effect-solar_ascension .ql-reward-world{background:repeating-conic-gradient(from 0deg at 50% 39%,rgba(255,238,130,.28) 0 4deg,transparent 5deg 15deg);animation:ql-slow-spin 18s linear infinite}.ql-effect-solar_ascension .ql-fx-orb{display:block;left:50%;top:39%;width:19vmin;height:19vmin;border-radius:50%;background:radial-gradient(circle,#fff 0 8%,#fff7a8 22%,#fbbf24 58%,#ea580c);box-shadow:0 0 3vmin #fff,0 0 10vmin #f59e0b;transform:translate(-50%,-50%);animation:ql-sun-rise 2.2s cubic-bezier(.2,.8,.2,1) both}.ql-effect-solar_ascension .ql-fx-sigil{display:block;left:50%;top:40%;width:31vmin;height:31vmin;border:2px solid rgba(255,247,178,.78);transform:translate(-50%,-50%) rotate(45deg);box-shadow:0 0 28px #facc15;animation:ql-sigil-spin 9s linear infinite}

      .ql-effect-war_standard{--ql-primary:#a855f7;--ql-secondary:#ead5ff;--ql-shadow:#581c87}.ql-effect-war_standard::before{background:linear-gradient(90deg,rgba(88,28,135,.42),transparent 38% 62%,rgba(88,28,135,.42)),radial-gradient(circle at 50% 64%,rgba(168,85,247,.35),transparent 42%),rgba(2,0,8,.5)}.ql-effect-war_standard .ql-fx-banner{display:block;top:10%;width:19vmin;height:49vmin;border-top:1.3vmin solid #d8b4fe;background:linear-gradient(135deg,#2e1065,#7e22ce 55%,#1e093e);box-shadow:0 0 30px #7e22ce;clip-path:polygon(0 0,100% 0,100% 84%,50% 100%,0 84%);animation:ql-banner-drop 1.5s cubic-bezier(.2,.9,.2,1) both}.ql-effect-war_standard .ql-fx-banner::after{content:"⚔";position:absolute;inset:22% 0 auto;text-align:center;font-size:8vmin;color:#f3e8ff;text-shadow:0 0 16px #fff}.ql-effect-war_standard .ql-fx-banner-left{left:13%;transform:rotate(-4deg)}.ql-effect-war_standard .ql-fx-banner-right{right:13%;transform:rotate(4deg)}.ql-effect-war_standard .ql-fx-sigil,.ql-effect-hero_summoning .ql-fx-sigil{display:block;left:50%;top:46%;width:31vmin;height:31vmin;border:2px solid var(--ql-primary);border-radius:50%;box-shadow:0 0 25px var(--ql-primary),inset 0 0 25px var(--ql-primary);transform:translate(-50%,-50%);animation:ql-sigil-spin 7s linear infinite}.ql-effect-war_standard .ql-fx-ring{display:block;top:63%;transform:rotateX(68deg)}

      .ql-effect-mimic_ambush{--ql-primary:#fbbf24;--ql-secondary:#fef3c7;--ql-shadow:#92400e}.ql-effect-mimic_ambush::before{background:radial-gradient(circle at 50% 58%,rgba(251,191,36,.35),transparent 32%),linear-gradient(rgba(3,18,12,.18),rgba(0,0,0,.7))}.ql-effect-mimic_ambush .ql-fx-chest{display:block;left:50%;top:42%;width:31vmin;height:19vmin;border:1.5vmin solid #5b270b;border-radius:2vmin;background:repeating-linear-gradient(90deg,#713f12 0 12%,#a16207 13% 25%);box-shadow:0 3vmin 5vmin #000,0 0 4vmin #fbbf24;transform:translate(-50%,-50%);animation:ql-chest-bite .9s ease-in-out 1.3s 5}.ql-effect-mimic_ambush .ql-fx-chest::before{content:"";position:absolute;left:-1.5vmin;right:-1.5vmin;bottom:92%;height:12vmin;border:1.5vmin solid #5b270b;border-radius:5vmin 5vmin 1vmin 1vmin;background:repeating-linear-gradient(90deg,#92400e 0 12%,#ca8a04 13% 25%);transform-origin:bottom;animation:ql-lid-open var(--ql-duration) ease both}.ql-effect-mimic_ambush .ql-fx-chest::after{content:"▲ ▲ ▲ ▲ ▲";position:absolute;left:0;right:0;top:-2.5vmin;text-align:center;font-size:3.2vmin;letter-spacing:.4vmin;color:#fff7d6;text-shadow:0 0 8px #000}

      .ql-effect-hero_summoning{--ql-primary:#e879f9;--ql-secondary:#fae8ff;--ql-shadow:#86198f}.ql-effect-hero_summoning::before{background:radial-gradient(circle at 50% 47%,rgba(217,70,239,.4),transparent 35%),linear-gradient(90deg,rgba(88,28,135,.4),transparent 25% 75%,rgba(88,28,135,.4)),rgba(2,0,9,.65)}.ql-effect-hero_summoning .ql-fx-sigil{width:42vmin;height:42vmin;border-style:double;border-width:1vmin}.ql-effect-hero_summoning .ql-fx-sigil::before,.ql-effect-hero_summoning .ql-fx-sigil::after{content:"";position:absolute;inset:10%;border:2px solid #f5d0fe;transform:rotate(45deg);box-shadow:0 0 24px #e879f9}.ql-effect-hero_summoning .ql-fx-sigil::after{inset:26%;transform:rotate(-45deg)}.ql-effect-hero_summoning .ql-fx-rift{display:block;left:50%;top:5%;width:5vmin;height:64%;background:linear-gradient(90deg,transparent,#fff 43% 57%,transparent);filter:drop-shadow(0 0 3vmin #d946ef);transform:translateX(-50%);animation:ql-beam 2s ease both}

      .ql-effect-ravenstorm{--ql-primary:#818cf8;--ql-secondary:#e0e7ff;--ql-shadow:#312e81}.ql-effect-ravenstorm::before{background:linear-gradient(rgba(10,10,35,.35),rgba(0,0,5,.78)),repeating-linear-gradient(102deg,transparent 0 12%,rgba(99,102,241,.12) 13%,transparent 14% 25%)}.ql-effect-ravenstorm .ql-fx-lightning{display:block;left:50%;top:-5%;width:3vmin;height:65%;background:#eef2ff;clip-path:polygon(55% 0,100% 0,66% 39%,94% 39%,5% 100%,35% 53%,8% 53%);filter:drop-shadow(0 0 2.5vmin #818cf8);transform:translateX(-50%) rotate(8deg);animation:ql-lightning 2.6s steps(1) infinite}.ql-effect-ravenstorm .ql-fx-orb{display:block;left:50%;top:43%;width:23vmin;height:23vmin;border:1px solid #a5b4fc;border-radius:50%;background:radial-gradient(circle,rgba(10,10,30,.85),rgba(49,46,129,.7));box-shadow:0 0 5vmin #6366f1,inset 0 0 4vmin #312e81;transform:translate(-50%,-50%)}

      .ql-effect-scarlet_moon{--ql-primary:#ef4444;--ql-secondary:#fecaca;--ql-shadow:#7f1d1d}.ql-effect-scarlet_moon::before{background:linear-gradient(rgba(20,0,2,.15),rgba(10,0,0,.75)),radial-gradient(circle at 50% 36%,rgba(239,68,68,.28),transparent 36%)}.ql-effect-scarlet_moon .ql-fx-orb{display:block;left:50%;top:35%;width:30vmin;height:30vmin;border-radius:50%;background:radial-gradient(circle at 37% 32%,#ffada7 0 3%,#dc2626 27%,#7f1d1d 70%,#290405);box-shadow:0 0 4vmin #ef4444,0 0 13vmin rgba(185,28,28,.7);transform:translate(-50%,-50%);animation:ql-moon-rise 2.5s cubic-bezier(.2,.8,.2,1) both}.ql-effect-scarlet_moon .ql-fx-sigil{display:block;left:50%;top:36%;width:42vmin;height:42vmin;border:1px solid rgba(254,202,202,.65);border-radius:50%;transform:translate(-50%,-50%);animation:ql-sigil-spin 13s linear infinite}.ql-effect-scarlet_moon .ql-fx-ground{display:block;left:0;right:0;bottom:0;height:34%;background:linear-gradient(165deg,transparent 48%,rgba(20,0,0,.95) 49%),linear-gradient(195deg,transparent 53%,#050000 54%)}

      .ql-effect-dragon_flyover{--ql-primary:#fb923c;--ql-secondary:#ffedd5;--ql-shadow:#9a3412}.ql-effect-dragon_flyover::before{background:linear-gradient(rgba(5,8,14,.2),rgba(30,6,0,.72)),radial-gradient(ellipse at 50% 80%,rgba(249,115,22,.45),transparent 42%)}.ql-effect-dragon_flyover .ql-fx-dragon{display:block;left:-35%;top:24%;width:38vmin;height:10vmin;border-radius:50% 70% 40% 50%;background:#050507;box-shadow:0 2vmin 3vmin #000;animation:ql-dragon-pass 5.2s cubic-bezier(.35,.1,.65,.9) .5s both}.ql-effect-dragon_flyover .ql-fx-dragon::before,.ql-effect-dragon_flyover .ql-fx-dragon::after{content:"";position:absolute;top:-7vmin;width:24vmin;height:20vmin;background:#060609;clip-path:polygon(0 100%,45% 0,100% 82%,55% 58%)}.ql-effect-dragon_flyover .ql-fx-dragon::before{right:57%;transform:rotate(-14deg)}.ql-effect-dragon_flyover .ql-fx-dragon::after{left:57%;transform:scaleX(-1) rotate(-14deg)}.ql-effect-dragon_flyover .ql-fx-ground{display:block;left:-10%;right:-10%;bottom:-12%;height:38%;background:radial-gradient(ellipse at 50% 100%,#fff7ae,#ff6b00 25%,#a61b00 48%,transparent 70%);filter:blur(1vmin);animation:ql-fire-sweep 5s ease 3.1s both}

      .ql-effect-bladefall{--ql-primary:#22d3ee;--ql-secondary:#cffafe;--ql-shadow:#155e75}.ql-effect-bladefall::before{background:linear-gradient(rgba(0,13,20,.2),rgba(0,4,10,.78)),radial-gradient(ellipse at 50% 12%,rgba(34,211,238,.42),transparent 42%)}.ql-effect-bladefall .ql-fx-rift{display:block;left:12%;right:12%;top:12%;height:1.5vmin;background:#ecfeff;box-shadow:0 0 2vmin #22d3ee,0 0 7vmin #0891b2;transform:rotate(-4deg) scaleX(0);animation:ql-rift-open var(--ql-duration) ease both}.ql-effect-bladefall .ql-fx-sword{display:block;left:50%;top:3%;width:3.2vmin;height:64vmin;background:linear-gradient(90deg,#164e63,#ecfeff 45%,#67e8f9 58%,#083344);clip-path:polygon(50% 0,100% 15%,72% 82%,100% 86%,100% 91%,60% 89%,50% 100%,40% 89%,0 91%,0 86%,28% 82%,0 15%);filter:drop-shadow(0 0 2.5vmin #22d3ee);transform:translateX(-50%);animation:ql-final-blade 3s cubic-bezier(.2,.8,.2,1) 4.5s both}.ql-effect-bladefall .ql-reward-particle{width:.8vmin;height:12vmin;background:linear-gradient(#e6fdff,#22d3ee 70%,transparent);clip-path:polygon(50% 0,100% 18%,65% 100%,35% 100%,0 18%);font-size:0}

      .ql-effect-worldtree{--ql-primary:#34d399;--ql-secondary:#fef3c7;--ql-shadow:#065f46}.ql-effect-worldtree::before{background:radial-gradient(circle at 50% 35%,rgba(52,211,153,.25),transparent 36%),linear-gradient(rgba(0,20,13,.12),rgba(1,8,5,.74))}.ql-effect-worldtree .ql-fx-tree{display:block;left:50%;bottom:13%;width:9vmin;height:48vmin;background:linear-gradient(90deg,#3f220c,#f2c66d 48%,#5c310f);clip-path:polygon(40% 100%,45% 42%,12% 5%,44% 30%,50% 0,57% 30%,89% 8%,60% 44%,66% 100%);filter:drop-shadow(0 0 2vmin #34d399);transform:translateX(-50%) scaleY(0);transform-origin:bottom;animation:ql-tree-grow 3s cubic-bezier(.2,.9,.2,1) .4s both}.ql-effect-worldtree .ql-fx-tree::before{content:"";position:absolute;left:50%;top:-11vmin;width:56vmin;height:32vmin;border-radius:50%;background:radial-gradient(circle at 25% 60%,#fde68a 0 2%,transparent 3%),radial-gradient(circle at 68% 36%,#fef3c7 0 2%,transparent 3%),radial-gradient(ellipse,#6ee7b7 0 10%,#047857 48%,rgba(6,78,59,.12) 70%);box-shadow:0 0 7vmin #10b981;transform:translateX(-50%)}.ql-effect-worldtree .ql-fx-ground{display:block;left:50%;bottom:8%;width:76vmin;height:18vmin;border-radius:50%;border:1px solid #6ee7b7;box-shadow:0 0 4vmin #10b981,inset 0 0 4vmin #047857;transform:translateX(-50%) rotateX(68deg);animation:ql-ground-bloom 3s ease 1s both}

      .ql-effect-final_eclipse{--ql-primary:#eab308;--ql-secondary:#fff4b0;--ql-shadow:#713f12}.ql-effect-final_eclipse::before{background:radial-gradient(circle at 50% 36%,#020203 0 13%,#fff9c4 13.5%,#f59e0b 15%,rgba(234,179,8,.25) 22%,rgba(0,0,0,.9) 50%),#000}.ql-effect-final_eclipse .ql-reward-world{background:repeating-conic-gradient(from 18deg at 50% 36%,rgba(250,204,21,.28) 0 1deg,transparent 1.5deg 13deg);animation:ql-slow-spin 24s linear infinite}.ql-effect-final_eclipse .ql-fx-orb{display:block;left:50%;top:36%;width:25vmin;height:25vmin;border-radius:50%;background:#010102;box-shadow:0 0 1vmin #fff,0 0 4vmin #facc15,0 0 12vmin rgba(202,138,4,.8);transform:translate(-50%,-50%);animation:ql-eclipse-awaken 3s ease both}.ql-effect-final_eclipse .ql-fx-sigil{display:block;left:50%;top:36%;width:42vmin;height:42vmin;border:1px solid #fde68a;border-radius:50%;box-shadow:0 0 2vmin #eab308;transform:translate(-50%,-50%);animation:ql-sigil-spin 14s linear infinite}.ql-effect-final_eclipse .ql-fx-lightning{display:block;inset:0;background:repeating-linear-gradient(117deg,transparent 0 14%,rgba(254,240,138,.5) 14.2%,transparent 14.5% 24%);clip-path:polygon(0 0,100% 0,83% 31%,100% 53%,70% 59%,63% 100%,34% 71%,0 89%,12% 49%);opacity:.32;filter:drop-shadow(0 0 1vmin #eab308);animation:ql-fracture 3s steps(2) 2s both}.ql-effect-final_eclipse .ql-reward-panel{border-width:2px;box-shadow:0 0 70px rgba(234,179,8,.58),inset 0 0 35px rgba(234,179,8,.12)}

      .ql-reward-svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}.ql-reward-svg *{vector-effect:non-scaling-stroke}.ql-svg-hero{transform-origin:960px 520px;animation:ql-svg-hero-in 1.25s cubic-bezier(.16,1,.3,1) both}.ql-svg-float{transform-origin:center;animation:ql-svg-float 3.4s ease-in-out infinite}.ql-svg-spin{transform-origin:center;animation:ql-svg-rotate 18s linear infinite}.ql-svg-spin-reverse{transform-origin:center;animation:ql-svg-rotate-reverse 24s linear infinite}.ql-svg-pulse{transform-origin:center;animation:ql-svg-pulse 2.2s ease-in-out infinite}.ql-svg-ring{transform-origin:center;animation:ql-svg-ring 3.8s ease-out infinite}.ql-svg-ring:nth-of-type(2){animation-delay:1.2s}.ql-svg-ring:nth-of-type(3){animation-delay:2.4s}.ql-svg-draw{stroke-dasharray:1800;stroke-dashoffset:1800;animation:ql-svg-draw 2.4s ease .3s forwards}.ql-svg-flame{transform-origin:center bottom;animation:ql-svg-flame 1.05s ease-in-out infinite alternate}.ql-svg-flame:nth-child(2){animation-delay:-.35s}.ql-svg-flame:nth-child(3){animation-delay:-.7s}.ql-svg-sway{transform-origin:center bottom;animation:ql-svg-sway 3s ease-in-out infinite}.ql-svg-wing-left{transform-origin:950px 490px;animation:ql-svg-wing-left 1.15s ease-in-out infinite}.ql-svg-wing-right{transform-origin:970px 490px;animation:ql-svg-wing-right 1.15s ease-in-out infinite}.ql-svg-strike{animation:ql-svg-strike 3.1s ease-in-out infinite}.ql-svg-bloom{transform-origin:960px 840px;animation:ql-svg-bloom 3s cubic-bezier(.16,1,.3,1) both}.ql-svg-shard{transform-origin:center;animation:ql-svg-shard 4.6s ease-in-out infinite}.ql-svg-shard:nth-child(2n){animation-delay:-1.4s}.ql-svg-shard:nth-child(3n){animation-delay:-2.8s}
      .ql-svg-float,.ql-svg-shard{transform-box:fill-box}.ql-effect-solar_ascension .ql-reward-world,.ql-effect-final_eclipse .ql-reward-world{background:none;animation:none}
      .ql-effect-emberwake::before{background:radial-gradient(ellipse at 50% 70%,rgba(255,87,10,.24),transparent 35%),linear-gradient(rgba(14,4,0,.08),rgba(10,2,0,.42))}.ql-effect-wraithbell::before{background:radial-gradient(circle at 50% 43%,rgba(56,189,248,.17),transparent 34%),linear-gradient(rgba(0,8,20,.08),rgba(0,4,12,.48))}.ql-effect-solar_ascension::before{background:radial-gradient(circle at 50% 39%,rgba(250,204,21,.22),transparent 30%),linear-gradient(rgba(30,15,0,.05),rgba(30,12,0,.36))}.ql-effect-war_standard::before{background:radial-gradient(circle at 50% 55%,rgba(168,85,247,.18),transparent 38%),rgba(3,0,10,.3)}.ql-effect-mimic_ambush::before{background:radial-gradient(circle at 50% 56%,rgba(251,191,36,.2),transparent 34%),rgba(0,8,5,.28)}.ql-effect-dragon_flyover::before{background:linear-gradient(rgba(5,8,14,.05),rgba(30,6,0,.38))}

      @keyframes ql-scene-life{0%,100%{opacity:0}4%,88%{opacity:1}}
      @keyframes ql-title-glint{to{background-position:-240% 0}}@keyframes ql-impact-flash{0%,10%,16%,100%{opacity:0}12%{opacity:.88}14%{opacity:.12}42%{opacity:0}44%{opacity:.38}46%{opacity:0}}
      @keyframes ql-backdrop-in{from{opacity:0;transform:scale(1.15)}to{opacity:1;transform:scale(1)}}
      @keyframes ql-vignette{from{opacity:0}30%,to{opacity:1}}
      @keyframes ql-cinema-bars{0%,100%{transform:scaleY(0)}8%,88%{transform:scaleY(1)}}
      @keyframes ql-title-reveal{0%,8%{opacity:0;transform:translate(-50%,45px) scale(.97)}16%,88%{opacity:1;transform:translate(-50%,0) scale(1)}100%{opacity:0;transform:translate(-50%,-12px) scale(1.015)}}
      @keyframes ql-crest-reveal{0%,10%{opacity:0;transform:translateY(-50%) scale(.2) rotate(-90deg)}20%,88%{opacity:1;transform:translateY(-50%) scale(1) rotate(0)}100%{opacity:0;transform:translateY(-50%) scale(1.15) rotate(12deg)}}
      @keyframes ql-hero-name{0%,15%{opacity:0;letter-spacing:.3em;transform:scale(1.32);filter:blur(12px)}24%{opacity:1;letter-spacing:.045em;transform:scale(.98);filter:blur(0)}31%,88%{opacity:1;transform:scale(1)}100%{opacity:0;transform:scale(1.04)}}
      @keyframes ql-deed-reveal{0%,21%{opacity:0;transform:translateY(8px)}29%,90%{opacity:1;transform:translateY(0)}100%{opacity:0}}
      @keyframes ql-invocation-name{0%,25%{opacity:0;transform:translateY(10px)}34%,88%{opacity:1;transform:translateY(0)}100%{opacity:0}}
      @keyframes ql-plaque-scan{0%,18%{left:-35%;opacity:0}25%{opacity:1}48%,100%{left:112%;opacity:0}}
      @keyframes ql-safe-panel-reveal{0%,8%{opacity:0;transform:translateY(34px) scale(.98)}16%,88%{opacity:1;transform:translateY(0) scale(1)}100%{opacity:0;transform:translateY(-8px) scale(1.01)}}
      @keyframes ql-fall{0%{opacity:0;transform:translate3d(0,-8vh,0) rotate(0)}12%{opacity:1}100%{opacity:0;transform:translate3d(var(--drift),118vh,0) rotate(520deg)}}
      @keyframes ql-rise{0%{opacity:0;transform:translate3d(0,8vh,0) scale(.5)}15%{opacity:1}100%{opacity:0;transform:translate3d(var(--drift),-105vh,0) scale(1.35) rotate(260deg)}}
      @keyframes ql-drift{0%{opacity:0;transform:translate3d(-8vw,10vh,0) scale(.4)}20%,75%{opacity:.9}100%{opacity:0;transform:translate3d(var(--drift),80vh,0) scale(1.4)}}
      @keyframes ql-flight{0%{opacity:0;transform:translate3d(-18vw,0,0) scale(.4)}15%,80%{opacity:1}100%{opacity:0;transform:translate3d(128vw,var(--drift),0) scale(1.4)}}
      @keyframes ql-ring{0%{opacity:.8;transform:translate(-50%,-50%) scale(.15)}100%{opacity:0;transform:translate(-50%,-50%) scale(4.8)}}
      @keyframes ql-slow-spin{to{transform:rotate(360deg) scale(1.08)}}@keyframes ql-sigil-spin{to{transform:translate(-50%,-50%) rotate(360deg)}}
      @keyframes ql-sword-drop{from{transform:translate(-50%,-90vh) rotate(4deg)}75%{transform:translate(-50%,4vh) rotate(4deg)}to{transform:translate(-50%,0) rotate(4deg)}}
      @keyframes ql-fire-breathe{from{transform:translateX(-50%) scale(.88);filter:blur(3px)}to{transform:translateX(-50%) scale(1.12);filter:blur(0)}}
      @keyframes ql-bell-swing{0%,100%{transform:translateX(-50%) rotate(-5deg)}50%{transform:translateX(-50%) rotate(5deg)}}
      @keyframes ql-sun-rise{from{opacity:0;transform:translate(-50%,80%) scale(.3)}to{opacity:1;transform:translate(-50%,-50%) scale(1)}}
      @keyframes ql-banner-drop{from{top:-70%;filter:blur(8px)}to{top:10%;filter:blur(0)}}
      @keyframes ql-lid-open{0%,12%{transform:rotateX(0)}24%,86%{transform:rotateX(118deg)}100%{transform:rotateX(0)}}@keyframes ql-chest-bite{50%{transform:translate(-50%,-50%) scale(1.08) rotate(-2deg)}}
      @keyframes ql-beam{from{opacity:0;transform:translateX(-50%) scaleY(0)}45%{opacity:1;transform:translateX(-50%) scaleY(1)}to{opacity:.5;transform:translateX(-50%) scaleX(3)}}
      @keyframes ql-lightning{0%,9%,12%,100%{opacity:0}10%,11%,45%,47%{opacity:1}}
      @keyframes ql-moon-rise{from{opacity:0;transform:translate(-50%,55%) scale(.5)}to{opacity:1;transform:translate(-50%,-50%) scale(1)}}
      @keyframes ql-dragon-pass{0%{left:-45%;transform:translateY(16vh) scale(.55) rotate(-8deg)}45%{transform:translateY(-5vh) scale(1.25) rotate(4deg)}100%{left:125%;transform:translateY(8vh) scale(.75) rotate(10deg)}}
      @keyframes ql-fire-sweep{from{opacity:0;transform:translateX(-70%)}30%,75%{opacity:1}to{opacity:0;transform:translateX(70%)}}
      @keyframes ql-rift-open{0%,100%{transform:rotate(-4deg) scaleX(0)}18%,78%{transform:rotate(-4deg) scaleX(1)}}
      @keyframes ql-final-blade{from{opacity:0;transform:translate(-50%,-110%)}60%{opacity:1;transform:translate(-50%,8%)}to{opacity:1;transform:translate(-50%,0)}}
      @keyframes ql-tree-grow{from{opacity:0;transform:translateX(-50%) scaleY(0)}to{opacity:1;transform:translateX(-50%) scaleY(1)}}@keyframes ql-ground-bloom{from{opacity:0;transform:translateX(-50%) rotateX(68deg) scale(0)}to{opacity:1;transform:translateX(-50%) rotateX(68deg) scale(1)}}
      @keyframes ql-eclipse-awaken{from{opacity:0;transform:translate(-50%,-50%) scale(3)}to{opacity:1;transform:translate(-50%,-50%) scale(1)}}@keyframes ql-fracture{from{opacity:0}to{opacity:.38}}
      @keyframes ql-svg-hero-in{from{opacity:0;transform:translateY(-120px) scale(.75)}to{opacity:1;transform:translateY(0) scale(1)}}@keyframes ql-svg-float{50%{transform:translateY(-15px)}}@keyframes ql-svg-rotate{to{transform:rotate(360deg)}}@keyframes ql-svg-rotate-reverse{to{transform:rotate(-360deg)}}
      @keyframes ql-svg-pulse{50%{opacity:.55;transform:scale(.94)}}@keyframes ql-svg-ring{0%{opacity:.7;transform:scale(.35)}100%{opacity:0;transform:scale(1.7)}}@keyframes ql-svg-draw{to{stroke-dashoffset:0}}@keyframes ql-svg-flame{from{transform:skewX(-3deg) scaleY(.9)}to{transform:skewX(4deg) scaleY(1.08)}}
      @keyframes ql-svg-sway{0%,100%{transform:rotate(-1.5deg)}50%{transform:rotate(1.5deg)}}@keyframes ql-svg-wing-left{50%{transform:rotate(10deg)}}@keyframes ql-svg-wing-right{50%{transform:rotate(-10deg)}}@keyframes ql-svg-strike{0%,42%,48%,100%{opacity:.12}44%,46%{opacity:1}}@keyframes ql-svg-bloom{from{opacity:0;transform:scaleY(.05)}to{opacity:1;transform:scaleY(1)}}@keyframes ql-svg-shard{50%{transform:translateY(24px) rotate(8deg)}}
      .ql-effect-emberwake .ql-svg-hero{animation:ql-ember-impact var(--ql-duration) cubic-bezier(.2,.85,.2,1) both}.ql-effect-wraithbell .ql-svg-hero{animation:ql-bell-toll var(--ql-duration) ease-in-out both}.ql-effect-solar_ascension .ql-svg-hero{animation:ql-solar-rise var(--ql-duration) cubic-bezier(.16,1,.3,1) both}.ql-effect-war_standard .ql-svg-hero{animation:ql-standard-slam var(--ql-duration) cubic-bezier(.16,1,.3,1) both}.ql-effect-mimic_ambush .ql-svg-hero{animation:ql-mimic-chaos var(--ql-duration) ease-in-out both}.ql-effect-hero_summoning .ql-svg-hero{animation:ql-hero-materialize var(--ql-duration) cubic-bezier(.16,1,.3,1) both}.ql-effect-ravenstorm .ql-svg-hero{animation:ql-raven-crest var(--ql-duration) ease-in-out both}.ql-effect-scarlet_moon .ql-svg-pulse{animation:ql-scarlet-rise var(--ql-duration) cubic-bezier(.16,1,.3,1) both}.ql-effect-dragon_flyover .ql-svg-hero{animation:ql-dragon-sweep var(--ql-duration) linear both}.ql-effect-bladefall .ql-svg-hero{animation:ql-blade-slam var(--ql-duration) cubic-bezier(.16,1,.3,1) both}.ql-effect-bladefall .ql-svg-shard{animation:ql-small-blade-fall 2.8s cubic-bezier(.3,.7,.2,1) infinite}.ql-effect-worldtree .ql-svg-bloom{animation:ql-svg-bloom 2.7s cubic-bezier(.16,1,.3,1) both,ql-tree-breathe 3.4s ease-in-out 2.7s infinite}.ql-effect-final_eclipse .ql-svg-hero{animation:ql-eclipse-arrival var(--ql-duration) cubic-bezier(.16,1,.3,1) both}
      .ql-mimic-lid{transform-box:fill-box;transform-origin:center bottom;animation:ql-mimic-lid var(--ql-duration) ease-in-out both}.ql-svg-raven-flight{transform-box:fill-box;transform-origin:center;animation:ql-raven-flight 4.2s linear infinite}.ql-svg-leaf{transform-box:fill-box;transform-origin:center;animation:ql-leaf-dance 4.8s ease-in-out infinite}.ql-dragon-fire{transform-box:fill-box;transform-origin:center bottom;animation:ql-dragon-fire var(--ql-duration) ease-in-out both}.ql-dragon-fireline{stroke-dasharray:280 90;animation:ql-fireline 1.2s linear infinite}
      @keyframes ql-ember-impact{0%,5%{opacity:0;transform:translateY(-620px) scale(.82)}13%{opacity:1;transform:translateY(28px) scale(1.08)}17%{transform:translateY(-14px) scale(.98)}21%,82%{transform:translateY(0) scale(1)}88%{transform:translateY(5px) scale(1.03)}100%{opacity:0;transform:translateY(70px) scale(1.08)}}
      @keyframes ql-bell-toll{0%,5%{opacity:0;transform:translateY(-180px) scale(.7)}14%{opacity:1;transform:translateY(0) scale(1.04) rotate(0)}22%{transform:rotate(-7deg)}30%{transform:rotate(7deg)}38%{transform:rotate(-5deg)}46%{transform:rotate(4deg)}54%,87%{transform:rotate(0) translateY(-8px)}100%{opacity:0;transform:translateY(-40px) scale(1.08)}}
      @keyframes ql-solar-rise{0%,5%{opacity:0;transform:translateY(420px) scale(.45)}22%{opacity:1;transform:translateY(0) scale(1)}38%{transform:scale(1.08)}52%,88%{transform:scale(1)}100%{opacity:0;transform:translateY(-90px) scale(1.16)}}
      @keyframes ql-standard-slam{0%,4%{opacity:0;transform:translateY(-760px) scaleX(.8)}16%{opacity:1;transform:translateY(34px) scaleX(1.04)}21%{transform:translateY(-12px)}26%,86%{transform:translateY(0)}100%{opacity:0;transform:translateY(90px) scale(1.06)}}
      @keyframes ql-mimic-chaos{0%,5%{opacity:0;transform:translateY(-520px) rotate(-8deg) scale(.65)}16%{opacity:1;transform:translateY(24px) rotate(3deg) scale(1.06)}21%{transform:translateY(-18px) rotate(-2deg)}27%{transform:translateY(0) rotate(0)}36%{transform:translateY(-22px) scaleY(1.08)}43%{transform:translateY(6px) scaleY(.9)}51%{transform:translateY(-18px) rotate(2deg)}59%,87%{transform:translateY(0) rotate(0)}100%{opacity:0;transform:translateY(110px) scale(.8)}}
      @keyframes ql-hero-materialize{0%,5%{opacity:0;filter:blur(24px);transform:scale(.08) rotate(-35deg)}22%{opacity:1;filter:blur(0);transform:scale(1.08) rotate(0)}30%{transform:scale(.98)}42%,86%{transform:scale(1)}100%{opacity:0;filter:blur(15px);transform:scale(1.28)}}
      @keyframes ql-raven-crest{0%,4%{opacity:0;transform:scale(.35) rotate(-18deg)}17%{opacity:1;transform:scale(1.08) rotate(3deg)}22%{transform:scale(.98) rotate(-2deg)}28%,86%{transform:scale(1) rotate(0)}43%,47%{transform:translateX(-10px)}45%,49%{transform:translateX(10px)}100%{opacity:0;transform:scale(1.22)}}
      @keyframes ql-scarlet-rise{0%,5%{opacity:0;transform:translateY(460px) scale(.55)}24%{opacity:1;transform:translateY(0) scale(1)}45%{transform:scale(1.05)}70%,88%{transform:scale(1)}100%{opacity:0;transform:translateY(-50px) scale(1.14)}}
      @keyframes ql-dragon-sweep{0%,5%{opacity:0;transform:translate(-1500px,240px) scale(.42) rotate(-9deg)}15%{opacity:1}43%{transform:translate(0,-45px) scale(1.08) rotate(2deg)}68%{opacity:1;transform:translate(1520px,100px) scale(.62) rotate(8deg)}69%,100%{opacity:0;transform:translate(1520px,100px) scale(.62)}}
      @keyframes ql-blade-slam{0%,34%{opacity:0;transform:translateY(-780px) scale(.72)}48%{opacity:1;transform:translateY(34px) scale(1.08)}53%{transform:translateY(-16px) scale(.98)}58%,88%{transform:translateY(0) scale(1)}100%{opacity:0;transform:translateY(70px) scale(1.08)}}
      @keyframes ql-small-blade-fall{0%{opacity:0;transform:translateY(-520px)}18%{opacity:1}75%{opacity:1;transform:translateY(510px)}100%{opacity:0;transform:translateY(610px)}}
      @keyframes ql-tree-breathe{0%,100%{transform:scale(1)}50%{transform:scale(1.035) translateY(-8px)}}
      @keyframes ql-eclipse-arrival{0%,5%{opacity:0;transform:scale(2.8)}22%{opacity:1;transform:scale(.92)}30%{transform:scale(1.05)}42%,84%{transform:scale(1)}90%{transform:scale(1.14)}100%{opacity:0;transform:scale(1.5)}}
      @keyframes ql-mimic-lid{0%,18%{transform:translateY(0) rotate(0)}24%,32%,40%{transform:translateY(-58px) rotate(-3deg)}28%,36%,44%{transform:translateY(8px) rotate(2deg)}52%,100%{transform:translateY(0) rotate(0)}}@keyframes ql-raven-flight{0%{opacity:0;transform:translate(-620px,80px) scale(.7) rotate(-8deg)}15%,75%{opacity:1}50%{transform:translate(0,-20px) scale(1.05) rotate(4deg)}100%{opacity:0;transform:translate(720px,70px) scale(.8) rotate(-4deg)}}
      @keyframes ql-leaf-dance{0%{opacity:0;transform:translate(-20px,-90px) rotate(0)}18%,75%{opacity:1}50%{transform:translate(24px,30px) rotate(190deg)}100%{opacity:0;transform:translate(-16px,150px) rotate(420deg)}}@keyframes ql-dragon-fire{0%,34%{opacity:0;transform:scaleY(.15)}43%{opacity:.95;transform:scaleY(1.15)}70%{opacity:.82;transform:scaleY(.88)}100%{opacity:0;transform:scaleY(.3)}}@keyframes ql-fireline{to{stroke-dashoffset:-370}}
      @media (max-aspect-ratio:3/4){.ql-reward-panel{width:91%;min-height:210px;padding:24px 92px}.ql-reward-crest{left:22px}.ql-reward-sub{right:18px}.ql-effect-war_standard .ql-fx-banner{width:23vmin;height:56vmin}.ql-effect-war_standard .ql-fx-banner-left{left:6%}.ql-effect-war_standard .ql-fx-banner-right{right:6%}.ql-reward-hero{font-size:clamp(32px,7vw,64px)}.ql-reward-title{font-size:clamp(18px,3.4vw,28px)}.ql-reward-tagline{white-space:normal;font-size:clamp(12px,2vw,18px)}}
      .ql-orientation-portrait .ql-reward-world,.ql-orientation-portrait.ql-anchor-right .ql-reward-world{top:2%;right:5%;left:5%;width:90%;height:29%;background:transparent!important;animation:none!important;filter:drop-shadow(0 14px 24px rgba(0,0,0,.52))}.ql-orientation-portrait .ql-reward-panel,.ql-orientation-portrait.ql-anchor-right .ql-reward-panel{right:4.5%;bottom:auto;left:4.5%;top:26%;width:91%;min-height:clamp(210px,13vh,270px);padding:clamp(22px,1.7vh,34px) clamp(82px,7.4vw,112px)}.ql-orientation-portrait .ql-reward-flash,.ql-orientation-portrait.ql-anchor-right .ql-reward-flash{right:0;left:0;top:0;width:100%;height:40%}.ql-orientation-portrait .ql-reward-hero{font-size:clamp(34px,3.4vh,62px)}.ql-orientation-portrait .ql-reward-title{font-size:clamp(18px,1.7vh,27px)}.ql-orientation-portrait .ql-reward-tagline{white-space:normal;font-size:clamp(12px,1vh,17px)}
      .ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-stage{inset:0}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-world,.ql-portrait-viewport-mismatch .ql-orientation-portrait.ql-anchor-right .ql-reward-world{top:0;right:10%;left:10%;width:80%;height:46%}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-panel,.ql-portrait-viewport-mismatch .ql-orientation-portrait.ql-anchor-right .ql-reward-panel{top:35%;right:9%;left:9%;width:82%;min-height:320px;padding:38px 160px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-flash{width:100%;height:64%}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-crest{left:44px;width:96px;height:96px;font-size:44px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-sub{right:42px;width:94px;font-size:14px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-meta{font-size:16px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-kicker{font-size:17px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-hero{font-size:72px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-deed{font-size:19px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-title{font-size:34px}.ql-portrait-viewport-mismatch .ql-orientation-portrait .ql-reward-tagline{font-size:20px}
    `;
    document.head.appendChild(style);
  }

  function rewardVectorScene(effectName) {
    const rays = Array.from({length: 24}, (_, index) => (
      `<line x1="960" y1="185" x2="960" y2="55" transform="rotate(${index * 15} 960 360)"/>`
    )).join("");
    const fallingBlades = Array.from({length: 13}, (_, index) => {
      const x = 270 + index * 116;
      const y = 85 + (index % 4) * 105;
      return `<g transform="translate(${x} ${y}) scale(${0.55 + (index % 3) * 0.18}) rotate(${index % 2 ? 8 : -8})"><g class="ql-svg-shard" style="animation-delay:-${(index % 7) * 0.32}s"><path d="M0 0 18 28 10 215 0 240-10 215-18 28Z" fill="url(#qlrSilver)" stroke="#a5f3fc" stroke-width="3"/><path d="M-45 205H45L31 222H-31Z" fill="#164e63" stroke="#67e8f9" stroke-width="4"/></g></g>`;
    }).join("");
    const birds = Array.from({length: 14}, (_, index) => {
      const x = 230 + (index * 137) % 1500;
      const y = 170 + (index * 83) % 380;
      const scale = 0.55 + (index % 4) * 0.17;
      return `<g transform="translate(${x} ${y}) scale(${scale})"><path class="ql-svg-raven-flight" style="animation-delay:-${(index % 6) * 0.58}s" d="M-54 16Q-18-20 0 8Q18-20 54 16Q18 2 0 29Q-18 2-54 16Z" fill="#07070d" stroke="#a5b4fc" stroke-width="3"/></g>`;
    }).join("");
    const leaves = Array.from({length: 20}, (_, index) => {
      const x = 390 + (index * 151) % 1160;
      const y = 170 + (index * 71) % 350;
      return `<g transform="translate(${x} ${y}) rotate(${index * 37})"><path class="ql-svg-leaf" style="animation-delay:-${(index % 8) * 0.44}s" d="M0-12Q17 0 0 18Q-17 0 0-12Z" fill="${index % 3 ? "#f8d77a" : "#6ee7b7"}"/></g>`;
    }).join("");
    const defs = `
      <defs>
        <linearGradient id="qlrSteel" x1="0" x2="1"><stop stop-color="#33261d"/><stop offset=".28" stop-color="#f8e8c5"/><stop offset=".48" stop-color="#fff"/><stop offset=".66" stop-color="#b86a2f"/><stop offset="1" stop-color="#21130c"/></linearGradient>
        <linearGradient id="qlrSilver" x1="0" x2="1"><stop stop-color="#0f2b38"/><stop offset=".35" stop-color="#d9fbff"/><stop offset=".53" stop-color="#fff"/><stop offset=".72" stop-color="#38bdf8"/><stop offset="1" stop-color="#082f49"/></linearGradient>
        <linearGradient id="qlrGold" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#713f12"/><stop offset=".3" stop-color="#fde68a"/><stop offset=".52" stop-color="#fff8cf"/><stop offset=".72" stop-color="#d97706"/><stop offset="1" stop-color="#451a03"/></linearGradient>
        <linearGradient id="qlrPurple" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#1e0638"/><stop offset=".48" stop-color="#a855f7"/><stop offset="1" stop-color="#2e1065"/></linearGradient>
        <radialGradient id="qlrFire"><stop stop-color="#fffbd1"/><stop offset=".25" stop-color="#ffb020"/><stop offset=".65" stop-color="#f0440b"/><stop offset="1" stop-color="#6f0900" stop-opacity="0"/></radialGradient>
        <radialGradient id="qlrSpirit"><stop stop-color="#effcff"/><stop offset=".22" stop-color="#7dd3fc"/><stop offset=".65" stop-color="#0369a1" stop-opacity=".6"/><stop offset="1" stop-color="#082f49" stop-opacity="0"/></radialGradient>
        <radialGradient id="qlrMoon"><stop stop-color="#fecaca"/><stop offset=".18" stop-color="#ef4444"/><stop offset=".72" stop-color="#7f1d1d"/><stop offset="1" stop-color="#250306"/></radialGradient>
        <filter id="qlrGlow" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="13" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
        <filter id="qlrSoft" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="28"/></filter>
      </defs>`;
    const scenes = {
      emberwake: `
        <ellipse cx="960" cy="760" rx="330" ry="82" fill="url(#qlrFire)" opacity=".48" filter="url(#qlrSoft)"/>
        <g fill="none" stroke="#fb923c" stroke-width="3" opacity=".72"><ellipse class="ql-svg-ring" cx="960" cy="760" rx="235" ry="54"/><ellipse class="ql-svg-ring" cx="960" cy="760" rx="235" ry="54"/><ellipse class="ql-svg-ring" cx="960" cy="760" rx="235" ry="54"/></g>
        <g class="ql-svg-hero" filter="url(#qlrGlow)">
          <g class="ql-svg-flame"><path d="M790 750Q825 650 890 704Q865 608 944 530Q920 670 970 700Q1003 585 1050 640Q1094 687 1135 750Z" fill="#f0440b" opacity=".82"/><path d="M850 752Q883 680 925 712Q924 640 970 592Q965 690 1010 715Q1033 662 1076 752Z" fill="#ffb020"/><path d="M910 753Q934 707 962 722Q969 685 991 659Q992 718 1027 753Z" fill="#fff8c5"/></g>
          <g>
            <path d="M960 152L986 205L977 610L960 676L943 610L934 205Z" fill="url(#qlrSteel)" stroke="#ffcf72" stroke-width="5"/>
            <path d="M960 190V617" stroke="#fff8dc" stroke-width="4" opacity=".7"/>
            <path d="M798 588Q870 552 943 579L960 611L977 579Q1050 552 1122 588L1095 628Q1028 608 982 633H938Q892 608 825 628Z" fill="url(#qlrGold)" stroke="#ffb347" stroke-width="6"/>
            <rect x="939" y="620" width="42" height="137" rx="16" fill="#24140d" stroke="#d97706" stroke-width="6"/>
            <path d="M937 644L982 672M937 687L982 715" stroke="#f2bb55" stroke-width="9"/>
            <path d="M960 748L1001 786L960 827L919 786Z" fill="url(#qlrGold)" stroke="#fff0aa" stroke-width="5"/>
            <circle cx="960" cy="594" r="18" fill="#4b1105" stroke="#ffd37b" stroke-width="5"/>
          </g>
        </g>
        <g fill="#49200c" stroke="#d97706" stroke-width="4"><path d="M677 787L734 741L807 759L816 817L737 838Z"/><path d="M1103 760L1176 742L1243 795L1192 843L1100 819Z"/><path d="M811 809L875 774L916 820L881 858Z"/><path d="M1007 821L1056 775L1112 815L1081 859Z"/></g>`,
      wraithbell: `
        <g fill="none" stroke="#7dd3fc" stroke-width="4" opacity=".72"><circle class="ql-svg-ring" cx="960" cy="485" r="220"/><circle class="ql-svg-ring" cx="960" cy="485" r="220"/><circle class="ql-svg-ring" cx="960" cy="485" r="220"/></g>
        <g class="ql-svg-hero ql-svg-float" filter="url(#qlrGlow)">
          <path d="M825 560Q830 366 930 326V282Q930 240 960 214Q990 240 990 282V326Q1090 366 1095 560L1152 630H768Z" fill="rgba(7,89,133,.46)" stroke="#dff9ff" stroke-width="9"/>
          <path d="M849 541Q858 387 960 350Q1062 387 1071 541" fill="none" stroke="#7dd3fc" stroke-width="6"/>
          <path d="M792 630Q960 680 1128 630" fill="none" stroke="#e0f2fe" stroke-width="14"/>
          <circle cx="960" cy="634" r="34" fill="url(#qlrSpirit)" stroke="#e0f2fe" stroke-width="6"/>
          <path d="M900 443Q960 405 1020 443M875 505Q960 457 1045 505" fill="none" stroke="#bae6fd" stroke-width="4" opacity=".7"/>
        </g>
        <g fill="none" stroke="#bae6fd" stroke-width="7" stroke-linecap="round" opacity=".8"><path class="ql-svg-draw" d="M345 720Q455 532 570 684T765 602"/><path class="ql-svg-draw" d="M1575 720Q1465 532 1350 684T1155 602"/></g>
        <g fill="url(#qlrSpirit)"><ellipse class="ql-svg-float" cx="500" cy="616" rx="34" ry="70"/><ellipse class="ql-svg-float" cx="1415" cy="630" rx="30" ry="64"/><ellipse class="ql-svg-float" cx="650" cy="535" rx="20" ry="46"/><ellipse class="ql-svg-float" cx="1280" cy="548" rx="22" ry="49"/></g>`,
      solar_ascension: `
        <g class="ql-svg-spin" stroke="#fde68a" stroke-width="9" opacity=".52">${rays}</g>
        <g class="ql-svg-hero" filter="url(#qlrGlow)"><circle cx="960" cy="360" r="172" fill="url(#qlrFire)"/><circle cx="960" cy="360" r="119" fill="#fff6ad"/><circle cx="960" cy="360" r="78" fill="#fffdf0"/><path d="M790 563L835 432L900 492L960 395L1020 492L1085 432L1130 563L1048 532L960 595L872 532Z" fill="url(#qlrGold)" stroke="#fff5bd" stroke-width="7"/></g>
        <path d="M280 776Q960 604 1640 776" fill="none" stroke="#facc15" stroke-width="9" opacity=".72" filter="url(#qlrGlow)"/><path d="M190 790H1730" stroke="#fff0a0" stroke-width="3"/>`,
      war_standard: `
        <g class="ql-svg-hero"><g class="ql-svg-sway"><path d="M485 185V838" stroke="url(#qlrGold)" stroke-width="22"/><path d="M495 218H820L760 420L820 615H495Z" fill="url(#qlrPurple)" stroke="#e9d5ff" stroke-width="7"/><path d="M565 310L648 245L731 310L696 418L648 486L600 418Z" fill="none" stroke="#f5d0fe" stroke-width="13"/><path d="M590 350L706 350M648 286V437" stroke="#f5d0fe" stroke-width="10"/></g><g class="ql-svg-sway"><path d="M1435 185V838" stroke="url(#qlrGold)" stroke-width="22"/><path d="M1425 218H1100L1160 420L1100 615H1425Z" fill="url(#qlrPurple)" stroke="#e9d5ff" stroke-width="7"/><path d="M1189 310L1272 245L1355 310L1320 418L1272 486L1224 418Z" fill="none" stroke="#f5d0fe" stroke-width="13"/><path d="M1214 350L1330 350M1272 286V437" stroke="#f5d0fe" stroke-width="10"/></g></g>
        <g class="ql-svg-spin" fill="none" stroke="#c084fc" stroke-width="5" opacity=".75"><circle cx="960" cy="540" r="190"/><path d="M960 326L1004 466L1150 466L1032 552L1077 692L960 605L843 692L888 552L770 466L916 466Z"/></g><ellipse cx="960" cy="770" rx="340" ry="70" fill="none" stroke="#a855f7" stroke-width="8" filter="url(#qlrGlow)"/>`,
      mimic_ambush: `
        <g class="ql-svg-hero ql-svg-float" filter="url(#qlrGlow)"><path class="ql-mimic-lid" d="M665 460Q960 326 1255 460L1196 565Q960 467 724 565Z" fill="#8a4b12" stroke="url(#qlrGold)" stroke-width="18"/><path d="M694 549H1226V766Q1226 820 1172 820H748Q694 820 694 766Z" fill="#713f12" stroke="url(#qlrGold)" stroke-width="18"/><path d="M715 576Q960 706 1205 576" fill="#180707" stroke="#3f1708" stroke-width="12"/><g fill="#fff4cf" stroke="#7c2d12" stroke-width="3"><path d="M755 588L795 666L834 605Z"/><path d="M850 618L900 696L936 628Z"/><path d="M985 630L1025 700L1072 619Z"/><path d="M1104 605L1140 673L1180 590Z"/></g><ellipse cx="960" cy="654" rx="65" ry="43" fill="#e11d48"/><circle cx="960" cy="568" r="42" fill="#111827" stroke="#fde68a" stroke-width="11"/><circle cx="960" cy="568" r="13" fill="#fff7c2"/></g>
        <g fill="url(#qlrGold)"><circle class="ql-svg-shard" cx="550" cy="490" r="27"/><circle class="ql-svg-shard" cx="1360" cy="520" r="22"/><path class="ql-svg-shard" d="M480 690L520 650L560 690L520 730Z"/><path class="ql-svg-shard" d="M1340 710L1385 665L1430 710L1385 755Z"/></g>`,
      hero_summoning: `
        <g class="ql-svg-spin" fill="none" stroke="#e879f9" stroke-width="7" filter="url(#qlrGlow)"><circle cx="960" cy="500" r="305"/><circle cx="960" cy="500" r="242"/><path d="M960 188L1052 374L1257 404L1108 549L1143 754L960 658L777 754L812 549L663 404L868 374Z"/></g><g class="ql-svg-spin-reverse" fill="none" stroke="#f5d0fe" stroke-width="4"><path d="M960 244L1216 648H704Z"/><path d="M960 720L704 316H1216Z"/></g>
        <g class="ql-svg-hero" filter="url(#qlrGlow)"><path d="M960 298Q905 298 884 355L852 484L790 710Q876 760 960 760Q1044 760 1130 710L1068 484L1036 355Q1015 298 960 298Z" fill="#160b22" stroke="#f0abfc" stroke-width="8"/><circle cx="960" cy="267" r="58" fill="#2e1065" stroke="#fae8ff" stroke-width="7"/><path d="M866 434L740 608M1054 434L1180 608" stroke="#f5d0fe" stroke-width="20" stroke-linecap="round"/><path d="M792 710L960 585L1128 710" fill="none" stroke="#d946ef" stroke-width="8"/></g>
        <path d="M960 92V865" stroke="#fff" stroke-width="8" opacity=".5" filter="url(#qlrGlow)"/>`,
      ravenstorm: `
        <g opacity=".88">${birds}</g><path class="ql-svg-strike" d="M1070 35L891 398H1014L814 810L1160 334H1022Z" fill="#eef2ff" stroke="#818cf8" stroke-width="8" filter="url(#qlrGlow)"/>
        <g class="ql-svg-hero" filter="url(#qlrGlow)"><circle cx="960" cy="515" r="220" fill="rgba(12,10,35,.72)" stroke="#a5b4fc" stroke-width="8"/><path d="M960 302L1010 452L1167 455L1042 549L1087 700L960 611L833 700L878 549L753 455L910 452Z" fill="none" stroke="#818cf8" stroke-width="11"/><path d="M826 553Q900 474 960 542Q1020 474 1094 553Q1015 527 960 623Q905 527 826 553Z" fill="#080812" stroke="#c7d2fe" stroke-width="6"/></g>`,
      scarlet_moon: `
        <circle class="ql-svg-pulse" cx="960" cy="375" r="248" fill="url(#qlrMoon)" filter="url(#qlrGlow)"/><circle cx="900" cy="300" r="42" fill="#991b1b" opacity=".45"/><circle cx="1040" cy="410" r="61" fill="#450a0a" opacity=".35"/><circle cx="1018" cy="260" r="25" fill="#7f1d1d" opacity=".5"/>
        <g class="ql-svg-spin" fill="none" stroke="#fca5a5" stroke-width="5" opacity=".62"><circle cx="960" cy="375" r="302"/><path d="M960 70V120M960 630V680M655 375H705M1215 375H1265M744 159L780 195M1140 555L1176 591M1176 159L1140 195M780 555L744 591"/></g>
        <path d="M0 850L230 700L410 780L610 640L790 790L1010 670L1220 805L1410 630L1600 760L1920 650V1080H0Z" fill="#080103"/><g fill="#170307"><path d="M260 720V430H350V720Z"/><path d="M280 430L305 350L330 430Z"/><path d="M1490 720V390H1590V720Z"/><path d="M1515 390L1540 300L1565 390Z"/></g>`,
      dragon_flyover: `
        <g class="ql-svg-hero ql-svg-float" fill="#090707" stroke="#fb923c" stroke-width="7" filter="url(#qlrGlow)"><path class="ql-svg-wing-left" d="M930 474Q706 205 245 238Q538 361 520 594Q702 457 928 535Z"/><path class="ql-svg-wing-right" d="M990 474Q1214 205 1675 238Q1382 361 1400 594Q1218 457 992 535Z"/><path d="M960 350Q1025 384 1038 482L1150 572L1030 556L996 780L960 870L924 780L890 556L770 572L882 482Q895 384 960 350Z"/><path d="M930 355L960 265L990 355L1055 306L1025 410H895L865 306Z"/></g>
        <path class="ql-dragon-fire" d="M0 845Q270 682 535 850T1050 831T1470 815T1920 812V1080H0Z" fill="url(#qlrFire)" opacity=".86" filter="url(#qlrGlow)"/><path class="ql-dragon-fireline" d="M0 892Q430 730 830 905T1530 832T1920 850" fill="none" stroke="#fff0a0" stroke-width="18" opacity=".65"/>`,
      bladefall: `
        <path d="M175 145Q960 42 1745 145" fill="none" stroke="#cffafe" stroke-width="13" filter="url(#qlrGlow)"/><path d="M195 160Q960 72 1725 160" fill="none" stroke="#0891b2" stroke-width="42" opacity=".35"/>
        <g filter="url(#qlrGlow)">${fallingBlades}</g><g class="ql-svg-hero" filter="url(#qlrGlow)"><path d="M960 195L1002 270L984 690L960 790L936 690L918 270Z" fill="url(#qlrSilver)" stroke="#cffafe" stroke-width="8"/><path d="M760 675Q860 620 936 657L960 695L984 657Q1060 620 1160 675L1114 730Q1027 695 986 729H934Q893 695 806 730Z" fill="#0e7490" stroke="#a5f3fc" stroke-width="8"/><circle cx="960" cy="696" r="25" fill="#ecfeff" stroke="#22d3ee" stroke-width="8"/></g>`,
      worldtree: `
        <ellipse cx="960" cy="850" rx="440" ry="95" fill="none" stroke="#6ee7b7" stroke-width="8" filter="url(#qlrGlow)"/><g class="ql-svg-bloom" filter="url(#qlrGlow)"><path d="M960 880Q912 726 940 598Q820 560 736 444Q858 492 926 506Q838 394 825 260Q925 380 962 459Q1004 337 1114 238Q1086 391 995 510Q1100 478 1245 386Q1150 525 1000 603Q1025 738 960 880Z" fill="#56351b" stroke="#f2c66d" stroke-width="10"/><path d="M959 620Q842 565 704 584M985 584Q1120 522 1285 550M926 502Q840 420 730 375M1002 494Q1100 390 1225 330" fill="none" stroke="#f6d887" stroke-width="17" stroke-linecap="round"/><g fill="#087f5b" stroke="#a7f3d0" stroke-width="5"><circle cx="688" cy="394" r="105"/><circle cx="810" cy="316" r="126"/><circle cx="955" cy="278" r="142"/><circle cx="1105" cy="312" r="128"/><circle cx="1242" cy="400" r="108"/><circle cx="787" cy="487" r="115"/><circle cx="1128" cy="477" r="120"/></g></g><g filter="url(#qlrGlow)">${leaves}</g>`,
      final_eclipse: `
        <g class="ql-svg-spin" stroke="#fde68a" stroke-width="7" opacity=".45">${rays}</g><g class="ql-svg-hero"><circle cx="960" cy="375" r="243" fill="#010102" stroke="#fff7c2" stroke-width="14" filter="url(#qlrGlow)"/><circle cx="960" cy="375" r="278" fill="none" stroke="#d97706" stroke-width="5"/><circle cx="960" cy="375" r="335" fill="none" stroke="#fde68a" stroke-width="3" stroke-dasharray="18 32"/></g>
        <g class="ql-svg-spin-reverse" fill="none" stroke="#facc15" stroke-width="6" opacity=".7"><path d="M960 65L1042 244L1237 220L1122 380L1260 520L1058 506L960 685L862 506L660 520L798 380L683 220L878 244Z"/></g>
        <g class="ql-svg-draw" fill="none" stroke="#fff4b0" stroke-width="8" filter="url(#qlrGlow)"><path d="M90 140L430 330L352 472L724 560L616 872"/><path d="M1830 118L1510 315L1585 476L1210 566L1315 890"/><path d="M755 0L820 170L760 285"/><path d="M1160 0L1095 170L1160 285"/></g>`,
    };
    const scene = scenes[effectName] || scenes.emberwake;
    return `<svg class="ql-reward-svg ql-svg-${effectName}" viewBox="0 0 1920 1080" preserveAspectRatio="xMidYMid meet" aria-hidden="true">${defs}${scene}</svg>`;
  }

  function renderStreamReward(payload) {
    ensureRewardStyles();
    document.querySelectorAll(".ql-reward-effect").forEach((node) => node.remove());
    const action = payload.action && typeof payload.action === "object" ? payload.action : {};
    const requestedEffect = String(payload.effect || "emberwake").replace(/[^a-z0-9_]/g, "");
    const legacyEffects = {
      bonfire: "emberwake", spectral_bell: "wraithbell", solar: "solar_ascension",
      rally: "war_standard", confetti: "mimic_ambush", entrance: "hero_summoning",
      blood_moon: "scarlet_moon", eclipse: "final_eclipse",
    };
    const effectName = legacyEffects[requestedEffect] || requestedEffect;
    const duration = config.rewardDurationMs || Math.max(4000, Math.min(20000, Number(payload.duration_ms || 6500)));
    const rarity = String(payload.rarity || "Arena");
    const rarityClass = rarity.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    const displayName = String(payload.display_name || "A HERO").trim().slice(0, 100) || "A HERO";
    const viewerTitle = String(payload.viewer_title || (
      rarity.toLowerCase() === "cursed" ? "QuestLog Harbinger" : "QuestLog Hero"
    )).trim().slice(0, 40) || "QuestLog Hero";
    const invocationVerb = String(action.headline || payload.headline || payload.invocation_verb || "HAS SUMMONED").trim().slice(0, 60) || "HAS SUMMONED";
    const abilityName = String(action.ability_name || payload.ability_name || payload.reward_name || "Arena Invocation").trim().slice(0, 120) || "Arena Invocation";
    const flavorText = String(action.flavor_text || payload.flavor_text || payload.tagline || "A hero has changed the atmosphere.").trim().slice(0, 240) || "A hero has changed the atmosphere.";
    const valueLabel = String(action.value_label || payload.value_label || "").trim().slice(0, 80);
    const layer = document.createElement("div");
    layer.className = `ql-reward-effect ql-effect-${effectName} ql-rarity-${rarityClass} ql-layout-${config.rewardLayout} ql-anchor-${config.rewardAnchor} ql-orientation-${config.rewardOrientation}`;
    window.cspSetStyle(layer, "--ql-duration", `${duration}ms`);
    layer.setAttribute("role", "status");
    layer.setAttribute("aria-label", `${displayName} ${invocationVerb} ${abilityName}`);
    const stage = document.createElement("div");
    stage.className = "ql-reward-stage";
    layer.appendChild(stage);
    const world = document.createElement("div");
    world.className = "ql-reward-world";
    world.innerHTML = rewardVectorScene(effectName);
    stage.appendChild(world);
    const flash = document.createElement("div");
    flash.className = "ql-reward-flash";
    stage.appendChild(flash);
    const panel = document.createElement("div");
    panel.className = "ql-reward-panel";
    const crestFallback = Array.from(displayName)[0] || "✦";
    const crest = makeSpan("ql-reward-crest", crestFallback);
    const avatarValue = String(payload.avatar_url || "").trim().slice(0, 1000);
    if (avatarValue) {
      try {
        const avatarUrl = new URL(avatarValue, window.location.origin);
        if (avatarUrl.protocol === "https:" || avatarUrl.origin === window.location.origin) {
          const avatar = document.createElement("img");
          avatar.className = "ql-reward-avatar";
          avatar.src = avatarUrl.href;
          avatar.alt = "";
          avatar.referrerPolicy = "no-referrer";
          avatar.addEventListener("error", () => {
            avatar.remove();
            crest.textContent = crestFallback;
          }, {once: true});
          crest.textContent = "";
          crest.appendChild(avatar);
        }
      } catch (_) {
        // Keep the initial crest when an account has no usable profile image.
      }
    }
    panel.appendChild(crest);
    const meta = document.createElement("div");
    meta.className = "ql-reward-meta";
    meta.appendChild(makeSpan("ql-reward-role", viewerTitle));
    panel.appendChild(meta);
    panel.appendChild(makeSpan("ql-reward-hero", displayName));
    panel.appendChild(makeSpan("ql-reward-deed", invocationVerb));
    panel.appendChild(makeSpan("ql-reward-title", abilityName));
    panel.appendChild(makeSpan("ql-reward-tagline", valueLabel ? `${flavorText} · ${valueLabel}` : flavorText));
    if (Number(payload.hero_points_cost || 0) > 0) {
      const receipt = document.createElement("div");
      receipt.className = "ql-reward-sub";
      receipt.appendChild(makeSpan("ql-reward-cost", `${Number(payload.hero_points_cost)} HP`));
      panel.appendChild(receipt);
    }
    stage.appendChild(panel);
    const particleSpecs = {
      emberwake: {glyphs: ["✦", "·", "▲"], motion: "rise", count: 24},
      wraithbell: {glyphs: ["◌", "○", "✧"], motion: "drift", count: 18},
      solar_ascension: {glyphs: ["✦", "✧", "◆"], motion: "fall", count: 18},
      war_standard: {glyphs: ["✦", "◆", "│"], motion: "rise", count: 16},
      mimic_ambush: {glyphs: ["●", "◆", "✦"], motion: "rise", count: 26},
      hero_summoning: {glyphs: ["ᚱ", "ᛉ", "✦", "◇"], motion: "rise", count: 20},
      ravenstorm: {glyphs: ["⌁", "︿", "⌁"], motion: "flight", count: 18},
      scarlet_moon: {glyphs: ["·", "◆", "✦"], motion: "fall", count: 20},
      dragon_flyover: {glyphs: ["▲", "✦", "·"], motion: "rise", count: 24},
      bladefall: {glyphs: [""], motion: "fall", count: 18},
      worldtree: {glyphs: ["◆", "❖", "✦"], motion: "fall", count: 24},
      final_eclipse: {glyphs: ["ᚱ", "ᛉ", "◇", "✦"], motion: "fall", count: 22},
    };
    const spec = particleSpecs[effectName] || particleSpecs.emberwake;
    for (let index = 0; index < spec.count; index += 1) {
      const particle = makeSpan(`ql-reward-particle ql-particle-${spec.motion}`, spec.glyphs[index % spec.glyphs.length]);
      window.cspSetStyle(particle, "--x", `${(index * 37 + 11) % 100}%`);
      window.cspSetStyle(particle, "--y", `${8 + ((index * 29) % 62)}%`);
      window.cspSetStyle(particle, "--delay", `${(index % 11) * -0.47}s`);
      window.cspSetStyle(particle, "--travel", `${3.6 + (index % 7) * 0.48}s`);
      window.cspSetStyle(particle, "--size", `${12 + (index % 5) * 5}px`);
      window.cspSetStyle(particle, "--drift", `${-18 + ((index * 13) % 42)}vw`);
      stage.appendChild(particle);
    }
    document.body.appendChild(layer);
    playRewardSound(String(payload.sound_cue || effectName));
    logFeed(
      payload.display_name || "Viewer",
      `${payload.test_only ? "previewed" : "invoked"} ${abilityName}`,
    );
    window.setTimeout(() => layer.remove(), duration + 250);
  }

  function ensureHorrorStyles() {
    if (byId("questlog-horror-effect-styles")) return;
    const style = document.createElement("style");
    style.id = "questlog-horror-effect-styles";
    style.textContent = `
      .ql-horror-effect{--ql-horror:#ef4444;position:fixed;inset:0;z-index:2147482900;pointer-events:none;overflow:hidden;color:#fee2e2;font-family:Arial,sans-serif;animation:ql-horror-life var(--ql-duration) ease both}
      .ql-horror-effect::before{content:"";position:absolute;inset:-8%;background:radial-gradient(circle at 50% 45%,transparent 0 18%,rgba(0,0,0,.58) 62%,rgba(0,0,0,.94));animation:ql-horror-breathe 1.7s ease-in-out infinite}
      .ql-horror-effect::after{content:"";position:absolute;inset:0;background:repeating-linear-gradient(0deg,transparent 0 4px,rgba(255,255,255,.025) 5px 6px);mix-blend-mode:screen;animation:ql-horror-static .13s steps(2) infinite}
      .ql-horror-flash{position:absolute;inset:0;background:var(--ql-horror);mix-blend-mode:screen;opacity:0;animation:ql-horror-flash var(--ql-duration) steps(1) both}
      .ql-horror-mark{position:absolute;left:50%;top:43%;width:min(34vw,420px);aspect-ratio:1;border:clamp(2px,.35vw,6px) solid var(--ql-horror);border-radius:50%;box-shadow:0 0 28px var(--ql-horror),inset 0 0 36px var(--ql-horror);opacity:.32;transform:translate(-50%,-50%);animation:ql-horror-mark var(--ql-duration) cubic-bezier(.2,.8,.2,1) both}
      .ql-horror-mark::before,.ql-horror-mark::after{content:"";position:absolute;left:50%;top:50%;width:132%;height:2px;background:var(--ql-horror);box-shadow:0 0 16px var(--ql-horror);transform:translate(-50%,-50%) rotate(45deg)}
      .ql-horror-mark::after{transform:translate(-50%,-50%) rotate(-45deg)}
      .ql-horror-panel{position:absolute;left:50%;bottom:8%;width:min(780px,82vw);box-sizing:border-box;padding:20px 34px;border:1px solid color-mix(in srgb,var(--ql-horror) 70%,white);background:linear-gradient(115deg,rgba(3,3,4,.96),rgba(28,4,8,.91),rgba(3,3,4,.96));box-shadow:0 20px 70px rgba(0,0,0,.75),0 0 34px color-mix(in srgb,var(--ql-horror) 38%,transparent);text-align:center;transform:translate(-50%,45px);animation:ql-horror-panel var(--ql-duration) cubic-bezier(.16,1,.3,1) both}
      .ql-horror-kicker{display:block;margin-bottom:7px;color:var(--ql-horror);font:900 clamp(9px,1vw,12px)/1 Arial,sans-serif;letter-spacing:.28em;text-transform:uppercase}
      .ql-horror-title{display:block;color:#fff;font:900 clamp(30px,4.2vw,64px)/1 Georgia,serif;letter-spacing:.05em;text-shadow:0 0 18px var(--ql-horror);text-transform:uppercase}
      .ql-horror-name{display:block;margin-top:9px;color:#fecaca;font:700 clamp(12px,1.4vw,18px)/1.2 Arial,sans-serif;letter-spacing:.12em;text-transform:uppercase}
      .ql-horror-effect-hunt .ql-horror-mark{border-radius:8%;transform:translate(-50%,-50%) rotate(45deg)}
      .ql-horror-effect-ritual{--ql-horror:#d946ef}.ql-horror-effect-sanity{--ql-horror:#dc2626}.ql-horror-effect-scare{--ql-horror:#fb7185}.ql-horror-effect-flashlight{--ql-horror:#facc15}
      .ql-horror-effect-flashlight::before{background:radial-gradient(ellipse at 50% 48%,rgba(254,240,138,.32),transparent 14%,rgba(0,0,0,.84) 52%,#000 82%);animation:ql-horror-lamp .18s steps(2) infinite}
      @keyframes ql-horror-life{0%,100%{visibility:hidden}1%,96%{visibility:visible}}
      @keyframes ql-horror-breathe{50%{transform:scale(1.07);filter:contrast(1.35)}}
      @keyframes ql-horror-static{50%{transform:translate(2px,-1px)}}
      @keyframes ql-horror-flash{0%{opacity:.82}2%{opacity:0}11%{opacity:.38}12%,100%{opacity:0}}
      @keyframes ql-horror-mark{0%{opacity:0;transform:translate(-50%,-50%) scale(3) rotate(-20deg)}14%{opacity:.56}72%{opacity:.24;transform:translate(-50%,-50%) scale(1) rotate(0)}100%{opacity:0;transform:translate(-50%,-50%) scale(.82) rotate(12deg)}}
      @keyframes ql-horror-panel{0%{opacity:0;transform:translate(-50%,70px);filter:blur(10px)}12%,72%{opacity:1;transform:translate(-50%,0);filter:none}100%{opacity:0;transform:translate(-50%,-12px);filter:blur(3px)}}
      @keyframes ql-horror-lamp{0%,47%{filter:brightness(.42)}48%,100%{filter:brightness(1.25)}}
    `;
    document.head.appendChild(style);
  }

  function renderHorrorAction(payload) {
    ensureHorrorStyles();
    document.querySelectorAll(".ql-horror-effect").forEach((node) => node.remove());
    const effectAliases = {
      sanity_drain: "sanity", trigger_scare: "scare", ritual_chant: "ritual",
      summon_hunt: "hunt", flashlight_flicker: "flashlight",
    };
    const effect = effectAliases[String(payload.effect || "").toLowerCase()] || "scare";
    const duration = Math.max(2500, Math.min(15000, Number(payload.duration_ms || 6500)));
    const displayName = String(payload.display_name || "A VIEWER").trim().slice(0, 100) || "A VIEWER";
    const actionName = String(payload.action_name || "THE NIGHTMARE STIRS").trim().slice(0, 100) || "THE NIGHTMARE STIRS";
    const layer = document.createElement("div");
    layer.className = `ql-horror-effect ql-horror-effect-${effect}`;
    window.cspSetStyle(layer, "--ql-duration", `${duration}ms`);
    layer.setAttribute("role", "status");
    layer.setAttribute("aria-label", `${displayName} triggered ${actionName}`);
    const flash = document.createElement("div");
    flash.className = "ql-horror-flash";
    layer.appendChild(flash);
    const mark = document.createElement("div");
    mark.className = "ql-horror-mark";
    layer.appendChild(mark);
    const panel = document.createElement("div");
    panel.className = "ql-horror-panel";
    panel.appendChild(makeSpan("ql-horror-kicker", payload.test_only ? "Nightmare preview" : "Viewer interference"));
    panel.appendChild(makeSpan("ql-horror-title", actionName));
    panel.appendChild(makeSpan("ql-horror-name", `${displayName} disturbed the stream`));
    layer.appendChild(panel);
    document.body.appendChild(layer);
    playRewardSound(effect === "flashlight" ? "bell" : (effect === "ritual" ? "eclipse" : "bloodmoon"));
    logFeed(displayName, `triggered ${actionName}`);
    window.setTimeout(() => layer.remove(), duration + 250);
  }

  function rosterEntry(key) {
    const roster = typeof ENCOUNTER_ROSTER !== "undefined" && Array.isArray(ENCOUNTER_ROSTER)
      ? ENCOUNTER_ROSTER
      : (Array.isArray(window.ENCOUNTER_ROSTER) ? window.ENCOUNTER_ROSTER : []);
    return roster.find((item) => item && item.id === key) || null;
  }

  function audioKit() {
    if (typeof AudioKit !== "undefined") return AudioKit;
    return window.AudioKit || null;
  }

  let rewardAudioContext = null;

  function playRewardSound(cue) {
    const existing = audioKit();
    if (existing && typeof existing.rewardSound === "function") {
      existing.rewardSound(cue);
      return;
    }
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    try {
      rewardAudioContext = rewardAudioContext || new AudioContextClass();
      const ctx = rewardAudioContext;
      if (ctx.state === "suspended") ctx.resume();
      const now = ctx.currentTime + 0.03;
      const compressor = ctx.createDynamicsCompressor();
      compressor.threshold.value = -18;
      compressor.ratio.value = 8;
      const master = ctx.createGain();
      master.gain.setValueAtTime(0.001, now);
      master.gain.exponentialRampToValueAtTime(0.11, now + 0.08);
      master.gain.exponentialRampToValueAtTime(0.001, now + 3.4);
      master.connect(compressor).connect(ctx.destination);
      const palettes = {
        forge: [82.41, 123.47, 164.81], bell: [220, 329.63, 659.25],
        radiance: [196, 293.66, 392, 587.33], warhorn: [73.42, 110, 146.83],
        mimic: [246.94, 369.99, 233.08, 349.23], summon: [130.81, 196, 261.63, 392],
        storm: [65.41, 98, 155.56], bloodmoon: [55, 82.41, 130.81],
        dragon: [49, 73.42, 110], bladefall: [174.61, 261.63, 523.25],
        worldtree: [146.83, 220, 329.63, 493.88], eclipse: [46.25, 69.3, 103.83, 207.65],
      };
      const notes = palettes[cue] || palettes.summon;
      notes.forEach((frequency, index) => {
        const start = now + index * 0.16;
        const oscillator = ctx.createOscillator();
        const gain = ctx.createGain();
        oscillator.type = cue === "bell" || cue === "worldtree" ? "sine" : (index % 2 ? "triangle" : "sawtooth");
        oscillator.frequency.setValueAtTime(frequency, start);
        oscillator.detune.setValueAtTime(index % 2 ? 7 : -7, start);
        gain.gain.setValueAtTime(0.001, start);
        gain.gain.exponentialRampToValueAtTime(0.16 / Math.max(1, notes.length - 1), start + 0.05);
        gain.gain.exponentialRampToValueAtTime(0.001, start + 2.15);
        oscillator.connect(gain).connect(master);
        oscillator.start(start);
        oscillator.stop(start + 2.25);
      });
      const rumble = ctx.createOscillator();
      const rumbleGain = ctx.createGain();
      rumble.type = "sine";
      rumble.frequency.setValueAtTime(cue === "eclipse" || cue === "dragon" ? 38 : 52, now);
      rumble.frequency.exponentialRampToValueAtTime(28, now + 2.4);
      rumbleGain.gain.setValueAtTime(0.001, now);
      rumbleGain.gain.exponentialRampToValueAtTime(0.12, now + 0.08);
      rumbleGain.gain.exponentialRampToValueAtTime(0.001, now + 2.6);
      rumble.connect(rumbleGain).connect(master);
      rumble.start(now);
      rumble.stop(now + 2.7);
    } catch (error) {
      // Some browser sources require a user gesture before audio can begin.
    }
  }

  function setHp(current, maximum) {
    const maxHp = Math.max(1, Number(maximum || 1));
    const currentHp = Math.max(0, Number(current || 0));
    const percent = Math.max(0, Math.min(100, (currentHp / maxHp) * 100));
    if (hpText) hpText.textContent = `${currentHp} / ${maxHp}`;
    if (hpFill) window.cspSetStyle(hpFill, "width", `${percent}%`);
    if (hpLag) window.cspSetStyle(hpLag, "width", `${percent}%`);
  }

  function startClock(expiresAt) {
    if (clockTimer) clearInterval(clockTimer);
    const update = () => {
      const remaining = Math.max(0, Number(expiresAt || 0) - Math.floor(Date.now() / 1000));
      const minutes = Math.floor(remaining / 60);
      const seconds = remaining % 60;
      if (timerText) timerText.textContent = `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
    };
    update();
    clockTimer = setInterval(update, 1000);
  }

  function showEncounter(data) {
    const definition = data.encounter || data;
    const art = rosterEntry(data.encounter_key || definition.encounter_key);
    encounter = {
      id: Number(data.encounter_id || data.id),
      key: data.encounter_key || definition.encounter_key,
      maxHp: Number(definition.max_hp || data.max_hp),
      currentHp: Number(data.current_hp ?? definition.current_hp ?? definition.max_hp),
      isBoss: Boolean(definition.is_boss ?? data.is_boss),
      expiresAt: Number(data.expires_at || (Math.floor(Date.now() / 1000) + Number(definition.duration_seconds || 0))),
    };
    if (enemyName) enemyName.textContent = definition.name || data.encounter_name || "UNKNOWN ENCOUNTER";
    if (enemySub) enemySub.textContent = (art && (art.sub || art.subtitle)) || definition.subtitle || definition.game || data.game_name || "Soulslike Encounter";
    if (tierText) tierText.textContent = definition.tier || data.tier || "ENCOUNTER";
    if (tierIcon) tierIcon.textContent = encounter.isBoss ? "👑" : "⚔️";
    if (tierBadge) tierBadge.classList.toggle("boss", encounter.isBoss);
    if (card) {
      card.classList.toggle("boss-tier", encounter.isBoss);
      card.classList.add("active");
    }
    if (hpFill) hpFill.classList.toggle("boss", encounter.isBoss);
    if (enemyAvatar && art && art.svg) enemyAvatar.innerHTML = art.svg;
    if (rewardText) rewardText.textContent = "QuestLog Hero Points";
    if (resultOverlay) resultOverlay.classList.remove("active");
    setHp(encounter.currentHp, encounter.maxHp);
    startClock(encounter.expiresAt);
  }

  function renderCombat(payload) {
    if (!encounter || encounter.id !== Number(payload.encounter_id)) return;
    encounter.currentHp = Number(payload.current_hp);
    setHp(encounter.currentHp, payload.max_hp || encounter.maxHp);
    const action = payload.command === "cast"
      ? "cast a spell"
      : payload.command === "dodge"
        ? (payload.dodged ? "dodged successfully" : "rolled outside the dodge window")
        : payload.critical ? "landed a critical hit" : "struck";
    logFeed(payload.display_name || "Tarnished", action, Number(payload.damage || 0));
    const audio = audioKit();
    if (audio && payload.damage > 0 && typeof audio.hitSound === "function") {
      audio.hitSound(Boolean(payload.critical));
    }
  }

  function renderEnd(payload) {
    if (clockTimer) clearInterval(clockTimer);
    if (telegraphBar) telegraphBar.classList.remove("active");
    const victory = Boolean(payload.victory);
    const participants = Array.isArray(payload.participants) ? payload.participants : [];
    const mvp = participants.slice().sort((a, b) => Number(b.damage || 0) - Number(a.damage || 0))[0];
    const awarded = (payload.rewards || []).reduce((sum, row) => sum + Number(row.hero_points_awarded || 0), 0);
    if (resultTitle) {
      resultTitle.textContent = victory ? "ENEMY FELLED" : "ENEMY ESCAPED";
      resultTitle.classList.toggle("loss", !victory);
    }
    if (resultReward) resultReward.textContent = awarded > 0 ? `+${awarded} Hero Points credited by QuestLog` : "Testing mode — no Hero Points credited";
    if (resultMvp) resultMvp.textContent = mvp ? `Top MVP: ${mvp.display_name} (${mvp.damage} DMG)` : "Prepare for the next encounter";
    if (resultOverlay) resultOverlay.classList.add("active");
    const audio = audioKit();
    if (victory && audio && typeof audio.victorySound === "function") audio.victorySound();
    encounter = null;
    setTimeout(() => {
      if (card) card.classList.remove("active");
      if (resultOverlay) resultOverlay.classList.remove("active");
    }, 8000);
  }

  function renderEvent(event) {
    const payload = event.payload || {};
    if (event.type === "scene_mode_changed") {
      applyActiveMode(payload.active_mode);
      window.dispatchEvent(new CustomEvent("questlog:arena-event", { detail: event }));
      return;
    }
    if (!modeActive || (payload.mode && payload.mode !== config.mode)) return;
    if (config.rewardsOnly) {
      if (["stream_reward_redeemed", "game_invocation"].includes(event.type) && config.renderRewards) {
        renderStreamReward(payload);
      }
      window.dispatchEvent(new CustomEvent("questlog:arena-event", { detail: event }));
      return;
    }
    if (event.type === "encounter_started") {
      const alreadyVisible = encounter && encounter.id === Number(payload.encounter_id);
      showEncounter(payload);
      if (!alreadyVisible) {
        logFeed("⚔️", `${payload.encounter.name} appeared — type !join`);
        const audio = audioKit();
        if (audio && typeof audio.spawnSound === "function") audio.spawnSound(Boolean(payload.encounter.is_boss));
      }
    } else if (event.type === "combat_action") {
      renderCombat(payload);
    } else if (event.type === "encounter_ended") {
      renderEnd(payload);
    } else if (event.type === "telegraph_started") {
      if (telegraphBar) {
        const label = telegraphBar.querySelector(".telegraph-text");
        if (label) label.textContent = `⚠️ INCOMING: ${payload.attack_name}!`;
        telegraphBar.classList.add("active");
      }
    } else if (event.type === "telegraph_ended") {
      if (telegraphBar) telegraphBar.classList.remove("active");
    } else if (event.type === "party_member_updated") {
      if (encounter && Number.isFinite(Number(payload.max_hp))) {
        encounter.maxHp = Number(payload.max_hp);
        encounter.currentHp = Number(payload.current_hp);
        setHp(encounter.currentHp, encounter.maxHp);
      }
      const defense = payload.armor_equipped
        ? `joined with armor${payload.reserve_armor_count ? " + 1 reserve" : ""}`
        : "joined the battle! (No Armor - 1 Hit)";
      logFeed(payload.display_name || "Tarnished", payload.revived ? "revived and returned to battle" : defense);
    } else if (event.type === "combat_blocked") {
      logFeed(payload.display_name || "Tarnished", payload.message || "cannot act");
    } else if (event.type === "defense_resolved") {
      (payload.members || []).forEach((member) => {
        const labels = {
          DODGED: `evaded ${payload.attack_name}`,
          ARMOR_BROKE_RESERVE_EQUIPPED: "armor broke — reserve equipped",
          ARMOR_SHATTERED: "armor shattered — now vulnerable",
          FELLED: `was FELLED by ${payload.attack_name}! Type !join to revive`,
        };
        logFeed(member.display_name || "Tarnished", labels[member.outcome] || member.outcome);
      });
    } else if (event.type === "viewer_command" && payload.command === "ping") {
      logFeed(payload.display_name || "QuestLog", "arena connection verified");
    } else if (event.type === "viewer_command" && payload.command === "points") {
      const message = payload.identity_linked
        ? `has ${Number(payload.hero_points || 0)} Hero Points`
        : "must link their stream account on QuestLog to view Hero Points";
      logFeed(payload.display_name || "Viewer", message);
    } else if (event.type === "viewer_command" && payload.command === "shop") {
      logFeed(payload.display_name || "Viewer", "can spend Hero Points at questlog.casual-heroes.com/shop/");
    } else if (["stream_reward_redeemed", "game_invocation"].includes(event.type) && config.renderRewards) {
      renderStreamReward(payload);
    }
    window.dispatchEvent(new CustomEvent("questlog:arena-event", { detail: event }));
  }

  async function fetchJson(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) throw new Error(`QuestLog request failed (${response.status})`);
    return response.json();
  }

  async function refreshSnapshot() {
    const body = await fetchJson(`${apiRoot}/`);
    const snapshot = body.data || {};
    if (!applyActiveMode(snapshot.session && snapshot.session.active_mode)) return;
    if (snapshot.encounter) showEncounter(snapshot.encounter);
    if (telegraphBar && snapshot.telegraph) {
      telegraphBar.classList.toggle("active", snapshot.telegraph.state === "open");
    }
  }

  async function initializeEventCursor() {
    try {
      const body = await fetchJson(`${apiRoot}/events/?after=latest`);
      const data = body.data || {};
      cursor = Number(data.next_cursor || 0);
      rememberCursor(cursor);
      cursorInitialized = true;
      return;
    } catch (latestError) {
      // Older QuestLog workers accept numeric cursors only. Walk to the tail
      // without replaying history. Rewards created after this page booted are
      // retained so a redemption cannot disappear during cursor discovery.
      let probe = 0;
      const startupEvents = [];
      for (let page = 0; page < 250; page += 1) {
        const body = await fetchJson(`${apiRoot}/events/?after=${probe}`);
        const data = body.data || {};
        const events = Array.isArray(data.events) ? data.events : [];
        events.forEach((event) => {
          if (Number(event.created_at || 0) >= bootedAt) startupEvents.push(event);
        });
        const next = Number(data.next_cursor || probe);
        if (next <= probe || events.length < 100) {
          probe = next;
          break;
        }
        probe = next;
      }
      cursor = probe;
      rememberCursor(cursor);
      cursorInitialized = true;
      startupEvents
        .filter((event, index, events) => events.findIndex((item) => item.cursor === event.cursor) === index)
        .sort((left, right) => Number(left.cursor || 0) - Number(right.cursor || 0))
        .forEach(renderEvent);
    }
  }

  async function poll() {
    let failures = 0;
    while (!stopped) {
      try {
        if (!cursorInitialized) {
          await initializeEventCursor();
        } else {
          const body = await fetchJson(`${apiRoot}/events/?after=${cursor}`);
          const data = body.data || {};
          (data.events || []).forEach(renderEvent);
          cursor = Number(data.next_cursor || cursor);
          rememberCursor(cursor);
        }
        failures = 0;
      } catch (error) {
        failures = Math.min(failures + 1, 4);
        console.warn("QuestLog arena event poll:", error.message);
      }
      const delay = config.pollMs * Math.max(1, failures);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }

  async function reportChat(msg) {
    if (!config.sessionId || !config.ingestToken) return;
    const raw = String(msg && msg.raw || "").trim();
    if (!allowedCommands.test(raw)) return;
    const sender = msg.sender || {};
    const streamer = msg.streamer || {};
    // Meld remains an intent-only adapter. In production Google/Twitch provider
    // evidence is authoritative; rewards-disabled testing sessions may apply
    // YouTube intent when Google's daily API quota is unavailable.
    const platform = String(sender.platform || streamer.platform || "").toUpperCase();
    if (platform !== "TWITCH" && platform !== "YOUTUBE") return;
    const senderUpid = String(sender.UPID || "");
    const nativeId = senderUpid.includes(";")
      ? senderUpid.split(";", 1)[0]
      : String(sender.id || "");
    const payload = {
      platform,
      platform_user_id: nativeId,
      sender_upid: senderUpid,
      streamer_upid: streamer.UPID,
      display_name: sender.displayname || sender.username || "Tarnished",
      message_id: msg.meta_id || msg.id,
      timestamp: msg.timestamp || new Date().toISOString(),
      command: raw,
    };
    try {
      await fetchJson(`${apiRoot}/commands/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Accept": "application/json",
          "X-QuestLog-Arena-Token": config.ingestToken,
        },
        body: JSON.stringify(payload),
      });
    } catch (error) {
      console.warn("QuestLog arena command report:", error.message);
    }
  }

  function attachFirehose() {
    if (window.__QUESTLOG_ARENA_FIREHOSE_ATTACHED__) return true;
    if (typeof window.Firehose !== "function") return false;
    const firehose = new window.Firehose();
    firehose.on("chat", reportChat);
    window.__QUESTLOG_ARENA_FIREHOSE_ATTACHED__ = true;
    return true;
  }

  // QuestLog's event stream remains the visual authority. Load Meld's official
  // Firehose dependency when the artifact did not include it, then use it only
  // to report command intent. This keeps V2 artifacts free of local combat code.
  if (!config.rewardsOnly && !attachFirehose()) {
    const firehoseScript = document.createElement("script");
    firehoseScript.src = "https://elements.meldstudio.co/cdn/v2/firehose.js";
    firehoseScript.async = true;
    firehoseScript.dataset.questlogFirehose = "true";
    firehoseScript.addEventListener("load", () => {
      if (!attachFirehose()) {
        console.warn("QuestLog arena: Meld Firehose loaded without exposing its constructor");
      }
    });
    firehoseScript.addEventListener("error", () => {
      console.warn("QuestLog arena: Meld Firehose could not be loaded; authoritative polling remains active");
    });
    document.head.appendChild(firehoseScript);
  }
  function previewReward(effectName) {
    const demos = {
      emberwake: ["Emberwake Shrine", "Rare", "KINDLED", "A fallen blade ignites. The whole Arena answers.", "forge", 8500],
      wraithbell: ["Wraithbell Procession", "Rare", "TOLLED", "The bell tolls. Restless spirits cross the veil.", "bell", 9000],
      solar_ascension: ["Solar Ascension", "Epic", "ASCENDED WITH", "A second sun rises—and crowns its chosen hero.", "radiance", 9500],
      war_standard: ["Oathbound War Standard", "Epic", "RAISED", "Twin standards fall. The hero's oath shakes the field.", "warhorn", 9500],
      mimic_ambush: ["Treasure Mimic Ambush", "Epic", "UNLEASHED", "Jackpot! Wait... why does the chest have teeth?", "mimic", 9000],
      hero_summoning: ["Legendary Hero Summoning", "Legendary", "ENTERED THROUGH", "A champion has crossed worlds to enter this battle.", "summon", 10000],
      ravenstorm: ["Ravenstorm Covenant", "Legendary", "SWORE THE", "Black wings blot out the sky. The covenant is watching.", "storm", 10000],
      scarlet_moon: ["Scarlet Moon Dominion", "Legendary", "AWAKENED", "The moon turns red. Shadows kneel to its herald.", "bloodmoon", 11000],
      dragon_flyover: ["Ancient Dragon Flyover", "Mythic", "CALLED FORTH", "A shadow crosses the realm. Then the sky catches fire.", "dragon", 11000],
      bladefall: ["Celestial Bladefall", "Mythic", "COMMANDED", "The firmament fractures. A thousand blades answer.", "bladefall", 11500],
      worldtree: ["Worldtree: Last Bloom", "Mythic", "RESTORED", "Roots remember every hero. Tonight, the Worldtree blooms.", "worldtree", 12000],
      final_eclipse: ["Eclipse: End of Grace", "Relic", "BECAME HERALD OF", "Light fails. Grace shatters. One name remains.", "eclipse", 12000],
    };
    const effect = String(effectName || "emberwake");
    const demo = demos[effect] || demos.emberwake;
    renderStreamReward({
      effect,
      reward_name: demo[0],
      rarity: demo[1],
      invocation_verb: demo[2],
      tagline: demo[3],
      sound_cue: demo[4],
      duration_ms: demo[5],
      display_name: config.demoName,
      platform: "QuestLog",
      test_only: true,
    });
  }

  window.QuestLogArena = {
    config,
    refresh: refreshSnapshot,
    preview: previewReward,
    stop: () => { stopped = true; },
  };
  if (config.rewardsOnly && config.demoEffect) {
    window.setTimeout(() => previewReward(config.demoEffect), 700);
  }
  async function boot() {
    try {
      await refreshSnapshot();
    } catch (error) {
      console.warn("QuestLog arena snapshot:", error.message);
    }
    setInterval(() => refreshSnapshot().catch(() => {}), 10000);
    poll();
  }
  boot();
})();
