// A deterministic field of fine filaments, drawn only when its container resizes.
export function drawField(canvas) {
  const observer = new ResizeObserver(() => {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(devicePixelRatio, 2);
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    const ctx = canvas.getContext('2d');
    ctx.scale(dpr, dpr);
    let seed = 45;
    const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < w * 0.4; i++) {
      ctx.fillStyle = 'rgba(181,211,255,' + rand() * 0.65 + ')';
      ctx.beginPath();
      ctx.arc(rand() * w, rand() * h, rand() * 1.15, 0, 2 * Math.PI);
      ctx.fill();
    }
    for (let j = 0; j < 2; j++) {
      const color = ctx.createLinearGradient(0, 0, w, 0);
      color.addColorStop(0, 'transparent');
      color.addColorStop(0.32, j ? '#3b7fff' : '#b581ff');
      color.addColorStop(0.63, j ? '#779aff' : '#734dff');
      color.addColorStop(1, j ? '#12caff' : '#ec79ff');
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      for (let i = 0; i < 75; i++) {
        const t = i / 74;
        ctx.globalAlpha = 0.18 + Math.pow(Math.cos(t * 3.14), 8) * 0.47;
        ctx.lineWidth = 0.65;
        ctx.beginPath();
        for (let x = 0; x <= w; x += 2) {
          const u = x / w;
          const y =
            h *
            (0.61 +
              (0.39 + 0.22 * t) * Math.sin(u * 7.9 - 1.68 + 2.22 * t + j * 1.37) * Math.sin(2.3 * u) +
              0.19 * Math.cos(13 * u + t * 3 + j) -
              0.12 * j);
          ctx.lineTo(x, y);
          if (i % 6 === 0 && x % 10 === 0) ctx.fillRect(x, y, 1.6, 1.6);
        }
        ctx.stroke();
      }
    }
  });
  observer.observe(canvas);
  return () => observer.disconnect();
}
