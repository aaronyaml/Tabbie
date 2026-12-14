/* Tabbie: the composer's outline (pairs with the "composer shape" block in gpt-look.css).
 *   card (focused, holding text, desktop): a continuous-corner squircle, the iOS kind, 0.6 smoothing: the curve
 *     eases out of the straight edge instead of meeting a circle arc. Radius: concentric with the send button in
 *     the bottom-right corner (its radius + gap, at least 23), the same on all four corners.
 *   pill (phones, empty, not focused): a true capsule, the ends full half circles.
 * iPhone Safari can't draw corner-shape, so the shape is drawn as a clip path sized to the box: the glass
 * (::before) is clipped to it and the focus ring (::after) is the 1px band between it and a 1px larger copy.
 * Recomputed on every size change (the morph animates height, so it follows frame by frame).
 */
(() => {
  'use strict';
  if (window.__gxShape) return;
  window.__gxShape = true;
  if (!(window.CSS && CSS.supports && CSS.supports('clip-path', 'path("M0 0L1 0L1 1Z")')) || !window.ResizeObserver) return;

  const root = document.documentElement;
  const R = 23, SMOOTH = 0.6;
  const rad = (d) => (d * Math.PI) / 180;
  const f = (n) => Math.round(n * 100) / 100;

  // Figma's corner smoothing (the same maths as figma-squircle), all four corners alike
  function corner(r, s, budget) {
    let p = (1 + s) * r;
    if (p > budget) { s = Math.max(0, Math.min(s, budget / r - 1)); p = Math.min(p, budget); }
    const arcMeasure = 90 * (1 - s);
    const arc = Math.sin(rad(arcMeasure / 2)) * r * Math.SQRT2;
    const alpha = (90 - arcMeasure) / 2;
    const p34 = r * Math.tan(rad(alpha / 2));
    const beta = 45 * s;
    const c = p34 * Math.cos(rad(beta));
    const d = c * Math.tan(rad(beta));
    let b = (p - arc - c - d) / 3;
    let a = 2 * b;
    if (a < 0 || b < 0) { a = 0; b = Math.max(0, p - arc - c - d); }
    return { a, b, c, d, p, arc, r };
  }
  function shape(x, y, w, h, r, s) {
    const budget = Math.min(w, h) / 2;
    r = Math.min(r, budget);
    const { a, b, c, d, p, arc } = corner(r, s, budget);
    const ab = a + b, abc = a + b + c, bc = b + c;
    return [
      `M${f(x + w - p)} ${f(y)}`,
      `c${f(a)} 0 ${f(ab)} 0 ${f(abc)} ${f(d)}`,
      `a${f(r)} ${f(r)} 0 0 1 ${f(arc)} ${f(arc)}`,
      `c${f(d)} ${f(c)} ${f(d)} ${f(bc)} ${f(d)} ${f(abc)}`,
      `L${f(x + w)} ${f(y + h - p)}`,
      `c0 ${f(a)} 0 ${f(ab)} ${f(-d)} ${f(abc)}`,
      `a${f(r)} ${f(r)} 0 0 1 ${f(-arc)} ${f(arc)}`,
      `c${f(-c)} ${f(d)} ${f(-bc)} ${f(d)} ${f(-abc)} ${f(d)}`,
      `L${f(x + p)} ${f(y + h)}`,
      `c${f(-a)} 0 ${f(-ab)} 0 ${f(-abc)} ${f(-d)}`,
      `a${f(r)} ${f(r)} 0 0 1 ${f(-arc)} ${f(-arc)}`,
      `c${f(-d)} ${f(-c)} ${f(-d)} ${f(-bc)} ${f(-d)} ${f(-abc)}`,
      `L${f(x)} ${f(y + p)}`,
      `c0 ${f(-a)} 0 ${f(-ab)} ${f(d)} ${f(-abc)}`,
      `a${f(r)} ${f(r)} 0 0 1 ${f(arc)} ${f(-arc)}`,
      `c${f(c)} ${f(-d)} ${f(bc)} ${f(-d)} ${f(abc)} ${f(-d)}`,
      'Z',
    ].join('');
  }

  let el = null, ro = null, last = '', fitR = 0;
  // the measured radius is remembered, so a reload (or a moment when the send button is mid-animation or
  // hidden) draws the same corners straight away instead of the 23px fallback
  try { const v = parseFloat(localStorage.getItem('gx-sq-r')); if (v >= R && v <= 34) fitR = v; } catch (_) {}
  // the card's corners all match the bottom-right one as the eye reads it: concentric with the round send
  // button tucked into that corner (its radius + its gap to the edge), so no corner looks tighter than another
  function cardR(w, h) {
    const b = document.getElementById('btnSend');
    if (b && b.offsetWidth && el.contains(b) && getComputedStyle(b).visibility !== 'hidden') {
      const br = b.getBoundingClientRect(), er = el.getBoundingClientRect();
      const gap = Math.min(er.right - br.right, er.bottom - br.bottom);
      if (gap >= 0 && gap < 24 && Math.abs(br.width - br.height) < 2 && br.width >= 30 && b.offsetWidth === Math.round(br.width)) {
        const v = Math.max(R, Math.min(34, br.width / 2 + gap));
        if (v !== fitR) { fitR = v; try { localStorage.setItem('gx-sq-r', String(v)); } catch (_) {} }
      }
    }
    return fitR || R;
  }
  function draw() {
    if (!el || !el.isConnected) return;
    const w = el.offsetWidth, h = el.offsetHeight;
    if (!w || !h) return;
    const pill = root.classList.contains('gx-pill');
    const r = pill ? h / 2 : cardR(w, h), s = pill ? 0 : SMOOTH;
    const bw = el.clientLeft || 0; // the box keeps a (transparent) border; the pseudo layers are offset over it
    const key = `${w}x${h}:${pill ? 1 : 0}:${bw}:${f(r)}`;
    if (key === last) return;
    last = key;
    // the ring sits on ::after (inset -1px): its own box is 2px larger, the inner hole is the glass's edge
    const fill = shape(0, 0, w, h, r, s);
    const ring = shape(0, 0, w + 2, h + 2, r + 1, s) + shape(1, 1, w, h, r, s);
    el.style.setProperty('--gx-sq-fill', `path("${fill}")`);
    el.style.setProperty('--gx-sq-ring', `path(evenodd, "${ring}")`);
    el.style.setProperty('--gx-sq-r', `${f(r)}px`);
    el.style.setProperty('--gx-sq-bw', `${bw}px`);
    if (!root.classList.contains('gx-sq')) root.classList.add('gx-sq');
  }
  function attach() {
    const b = document.getElementById('composerBox');
    if (b === el) return;
    if (ro) ro.disconnect();
    el = b; last = '';
    if (!el) { root.classList.remove('gx-sq'); return; }
    ro = new ResizeObserver(draw);
    ro.observe(el);
    draw();
    // the send button scales/fades in as text arrives: measure again once it has settled
    if (!el.__gxSendHook) {
      el.__gxSendHook = 1;
      const again = (e) => { if (e.target && e.target.id === 'btnSend') draw(); };
      el.addEventListener('transitionend', again);
      el.addEventListener('animationend', again);
      el.addEventListener('input', () => setTimeout(draw, 260), true);
    }
  }
  // pill <-> card flips a class on <html> (part of the key, so a same-size flip still redraws)
  new MutationObserver(draw).observe(root, { attributes: true, attributeFilter: ['class'] });
  new MutationObserver(attach).observe(document.body || root, { childList: true, subtree: true });
  attach();
  window.gxComposerShape = { shape, redraw: () => { last = ''; draw(); } };
})();
