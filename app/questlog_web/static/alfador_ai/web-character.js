
    /* =========================================================================
       SPECTRAL EMBERS CANVAS
       ========================================================================= */
    const mistCanvas = document.getElementById("mist-canvas");
    const mistCtx = mistCanvas.getContext("2d");
    let width, height;
    let animFrameId = null;
    let isRunning = true;

    function resize() {
      width = mistCanvas.width = mistCanvas.offsetWidth;
      height = mistCanvas.height = mistCanvas.offsetHeight;
    }
    window.addEventListener("resize", resize);
    resize();

    const particles = [];
    for (let i = 0; i < 18; i++) {
      particles.push({
        x: Math.random() * width,
        y: Math.random() * height,
        r: Math.random() * 1.8 + 0.8,
        speedX: (Math.random() - 0.5) * 0.25,
        speedY: -Math.random() * 0.5 - 0.15,
        alpha: Math.random() * 0.45 + 0.2,
        hue: Math.random() > 0.4 ? 275 : 38
      });
    }

    function renderEmbers() {
      if (!isRunning) return;
      mistCtx.clearRect(0, 0, width, height);

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        p.x += p.speedX;
        p.y += p.speedY;
        if (p.y < 0) {
          p.y = height + 10;
          p.x = Math.random() * width;
        }

        const grad = mistCtx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.r * 2.5);
        grad.addColorStop(0, `hsla(${p.hue}, 90%, 75%, ${p.alpha})`);
        grad.addColorStop(0.5, `hsla(${p.hue}, 85%, 60%, ${p.alpha * 0.6})`);
        grad.addColorStop(1, `hsla(${p.hue}, 80%, 50%, 0)`);

        mistCtx.beginPath();
        mistCtx.arc(p.x, p.y, p.r * 2.5, 0, Math.PI * 2);
        mistCtx.fillStyle = grad;
        mistCtx.fill();
      }

      animFrameId = requestAnimationFrame(renderEmbers);
    }
    renderEmbers();

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        if (animFrameId) {
          cancelAnimationFrame(animFrameId);
          animFrameId = null;
        }
      } else if (!animFrameId && isRunning) {
        animFrameId = requestAnimationFrame(renderEmbers);
      }
    });

    window.addEventListener("unload", () => {
      isRunning = false;
      if (animFrameId) cancelAnimationFrame(animFrameId);
    });
window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.origin !== window.location.origin) return;
  const state = event.data?.alfadorState;
  if (["idle", "summoned", "thinking", "speaking"].includes(state)) {
    document.body.className = "state-" + state;
  }
});
