/* Elric and Mustang for QuestLog.
 * const elric = ElricMustang.mount(element);
 * elric.setState('speaking'); */
(() => {
  'use strict';
  const STATES = [
    'idle',
    'summoned',
    'thinking',
    'speaking',
    'annoyed',
    'amused',
    'muted',
    'standby',
    'off',
  ];
  const c = {
    line: '#d9b0ff',
    deep: '#8f45e0',
    glow: '#a24cff',
    hot: '#fbf3ff',
    panel: '#1d0f2c',
  };
  // The site's existing portrait events may say "chatting"; it looks the same as speaking.
  const ALIASES = { chatting: 'speaking' };
  const base = new URL('art/', document.currentScript.src).href;
  const FILES = {
    elric: 'elric.webp',
    tail: 'mustang-tail.webp',
    body: 'mustang-body.webp',
    head: 'mustang-head.webp',
  };
  let serial = 0;
  const polar = (r, deg) => {
    const a = ((deg - 90) * Math.PI) / 180;
    return `${(r * Math.cos(a)).toFixed(1)} ${(r * Math.sin(a)).toFixed(1)}`;
  };

  const circle = (u) => {
    const at = [0, 72, 144, 216, 288],
      glyphs = [
        'M-7 6L0 -7L7 6Z',
        'M-8 -4Q-4 -9 0 -4T8 -4M-8 4Q-4 -1 0 4T8 4',
        'M0 -7A7 7 0 1 0 .1 -7M0 -1V1',
        'M-6 -6A7 7 0 1 0 6 -6M0 2V9',
        'M-7 -5H7M0 -5V8M-4 2H4',
      ];
    return `<g class="em-spell" transform="translate(140 566)"><circle class="em-halo" r="165" fill="url(#${u}halo)"/>
      <g class="em-r1" stroke="${c.line}" fill="none"><circle r="108" stroke-width="2.6"/><circle r="90" stroke-width="1.3"/><path stroke-width="1.5" d="${Array.from({ length: 60 }, (_, i) => `M${polar(i % 5 ? 98 : 94, i * 6)}L${polar(103, i * 6)}`).join('')}"/></g>
      <g class="em-r2" stroke="${c.line}" fill="none" stroke-linejoin="round"><path stroke-width="1.8" d="M${[0, 144, 288, 72, 216].map((a) => polar(88, a)).join('L')}Z"/><circle r="34" stroke-width="1.4"/>${at
        .map((a, i) => {
          const [x, y] = polar(72, a).split(' ');
          return `<g transform="translate(${x} ${y})"><circle r="15" fill="${c.panel}" stroke-width="1.8"/><path d="${glyphs[i]}" stroke="${c.hot}" stroke-width="1.7"/></g>`;
        })
        .join('')}</g>
      <g class="em-stone"><path d="M0 -30L20 -8L13 24H-13L-20 -8Z" fill="${c.glow}"/><path d="M0 -30L4 -3L20 -8Z" fill="${c.hot}"/><path d="M4 -3L20 -8L13 24Z" fill="${c.deep}"/><path d="M0 -30L-20 -8L4 -3Z" fill="${c.line}"/></g>
      <g class="em-mute"><circle r="36" fill="${c.panel}" stroke="${c.line}" stroke-width="3"/><path d="M-17 -8H-7L5 -19V19L-7 8H-17ZM13 -9L28 9M28 -9L13 9" fill="${c.hot}" stroke="${c.hot}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></g></g>
      ${[
        [70, 690],
        [150, 700],
        [200, 660],
        [110, 660],
        [180, 720],
      ]
        .map(
          ([x, y], i) =>
            `<path class="em-mote em-m${i}" d="M${x} ${y - 8}l4 8l-4 8l-4 -8z" fill="${c.line}"/>`,
        )
        .join('')}`;
  };
  const elricEyes = (u) =>
    [
      'M441 376C457 378 482 389 498 417C470 416 452 403 441 376Z',
      'M607 376C591 378 564 390 551 417C579 415 597 402 607 376Z',
    ]
      .map(
        (d, i) =>
          `<g class="em-eye em-e${i}"><path d="${d}" fill="${c.glow}" stroke="${c.glow}" stroke-width="7" filter="url(#${u}blur)"/><path d="${d}" fill="${c.hot}"/></g>`,
      )
      .join('') +
    `<g class="em-joy" fill="none" stroke-linecap="round">${['M446 408Q470 376 496 404', 'M552 404Q578 376 602 408'].map((d) => `<path d="${d}" stroke="${c.glow}" stroke-width="16" filter="url(#${u}blur)"/><path d="${d}" stroke="${c.hot}" stroke-width="7"/>`).join('')}</g>`;
  // Mustang's face sits in his own 380 x 470 frame, offset by 560, 600.
  const mustangEye = (x) =>
    `<g transform="translate(${x} 786)"><ellipse rx="12.500" ry="13" fill="#12070a"/><ellipse cy="2" rx="10" ry="10" fill="#5d3018"/><ellipse cy="5" rx="7" ry="5" fill="#b8763c" opacity=".8"/><circle r="6" fill="#0a0406"/><circle cx="-4" cy="-5" r="3.800" fill="#fff"/><circle cx="4" cy="4" r="1.700" fill="#ffe3c0"/></g>`;
  const mustangFace = `<g class="em-n-eyes">${mustangEye(670)}${mustangEye(744)}</g><g class="em-n-joy"><path d="M656 791Q670 771 684 790M730 790Q744 771 758 791"/></g><g class="em-n-sleep"><path d="M656 785Q670 797 684 786M730 786Q744 797 758 785"/></g>
    <path class="em-n-mouth" d="M707 830V838Q692 853 672 836M707 838Q722 853 742 836"/>
    <g class="em-n-frown"><path d="M707 830V843M682 857Q707 832 732 857"/><path d="M655 769L686 779M759 769L728 779"/></g>
    <g class="em-n-open"><path d="M688 845Q707 851 726 845Q724 872 707 874Q690 872 688 845Z" fill="#2a0c12"/><path d="M696 855Q707 849 718 855Q720 879 707 881Q694 879 696 855Z" fill="#c4636f"/></g>`;

  /** options.art can replace any file URL, for sites that add a hash to static file names. */
  const mount = (host, { art = {} } = {}) => {
    const u = `elric-${++serial}-`;
    const img = (file, cls) => {
      const image = document.createElement('img');
      image.className = cls;
      image.alt = '';
      image.draggable = false;
      image.src = art[file] ?? base + FILES[file];
      return image.outerHTML;
    };
    const root = document.createElement('div');
    root.className = 'elric-mustang';
    root.setAttribute('role', 'img');
    root.innerHTML = `<div class="em-frame"><div class="em-back"></div><div class="em-floor"></div>
      <div class="em-elric">${img('elric', 'em-art')}<svg class="em-over" viewBox="0 0 1024 1536" aria-hidden="true"><defs><radialGradient id="${u}halo"><stop offset="0" stop-color="${c.glow}" stop-opacity=".65"/><stop offset="1" stop-color="${c.glow}" stop-opacity="0"/></radialGradient><filter id="${u}blur" x="-60%" y="-120%" width="220%" height="340%"><feGaussianBlur stdDeviation="9"/></filter></defs>${elricEyes(u)}</svg></div>
      <svg class="em-cast" viewBox="0 0 1024 1536" aria-hidden="true">${circle(u)}</svg>
      <div class="em-mustang">${img('tail', 'em-art em-n-tail')}${img('body', 'em-art')}<div class="em-n-head">${img('head', 'em-art')}<svg class="em-over" viewBox="560 600 380 470" aria-hidden="true">${mustangFace}</svg></div></div></div>`;
    host.append(root);
    let timer, blinkTimer, state;
    const setState = (next, { hold = 0 } = {}) => {
      const name = String(next).toLowerCase(),
        value = ALIASES[name] ?? name;
      if (!STATES.includes(value)) return;
      clearTimeout(timer);
      state = value;
      root.dataset.portraitState = value;
      root.setAttribute('aria-label', `Elric and Mustang, ${value}`);
      if (hold) timer = setTimeout(() => setState('idle'), hold);
    };
    const still = () =>
      document.hidden ||
      root.dataset.motion === 'paused' ||
      (root.dataset.motion !== 'playing' && matchMedia('(prefers-reduced-motion: reduce)').matches);
    const blink = () => {
      blinkTimer = setTimeout(
        () => {
          if (!still()) {
            root.classList.add('em-blink');
            setTimeout(() => root.classList.remove('em-blink'), 140);
          }
          blink();
        },
        3000 + Math.random() * 4000,
      );
    };
    const visible = () => root.toggleAttribute('data-hidden', document.hidden);
    document.addEventListener('visibilitychange', visible);
    setState('idle');
    blink();
    return {
      setState,
      getState: () => state,
      setMotion: (on) => {
        root.dataset.motion = on ? 'playing' : 'paused';
      },
      destroy: () => {
        clearTimeout(timer);
        clearTimeout(blinkTimer);
        document.removeEventListener('visibilitychange', visible);
        root.remove();
      },
    };
  };
  window.ElricMustang = Object.freeze({ mount, STATES });
})();
