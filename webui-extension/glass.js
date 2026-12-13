/*!
 * Tabbie — liquid glass (plain JS, no build step). Styles live in glass.css.
 *
 * The refraction field is a port of the fragment shader in liquid-glass-js
 * (https://github.com/dashersw/liquid-glass-js) — Copyright (c) 2025 Armagan
 * Amcalar, MIT. Permission is hereby granted, free of charge, to any person
 * obtaining a copy of that software to deal in it without restriction,
 * provided this notice travels with it; it is provided "as is", without
 * warranty of any kind. Keep this header on any copy or port.
 * Ported from the liquid-glass skill's Angular directive (stormaref-skills/liquid-glass).
 *
 * What this file does:
 *  - bends the backdrop through the edge of a few floating surfaces (composer, Back, sidebar toggle, Agents
 *    pill): a displacement map baked per element size, used as backdrop-filter: url(#…). Chromium only
 *    (Safari parses it and paints nothing, so it's gated on engine); elsewhere glass.css's frosted
 *    fallback stays. Off on phones and with reduced motion/transparency.
 *  - glass is standard now: always on (the old Settings switch and its "off" setting are gone).
 */
(() => {
  'use strict';
  if (window.__hxGlass) return;
  window.__hxGlass = true;

  const KEY = 'hx-glass';
  const root = document.documentElement;
  try { localStorage.removeItem(KEY); } catch (_) {}
  root.classList.add('hx-glass');

  // ── refraction ──────────────────────────────────────────────────────────────────────────────────
  const PRESET = { edgeIntensity: 0.015, rimIntensity: 0.028, baseIntensity: 0.05, edgeDistance: 0.5, rimDistance: 1.7,
    baseDistance: 0.2, cornerBoost: 0.06, rippleEffect: 0.26, blurRadius: 2, warp: false };
  const SUPERSAMPLE = 2, MAX_MAP_EDGE = 1400, BLUR_STD_PER_RADIUS = 0.35;
  // [selector, config overrides]. The composer frosts more: what you type sits on it.
  const TARGETS = [
    ['#composerBox', { blurRadius: 14 }],
    ['.hx-back', {}],
    ['#hxSidebarToggle', {}],
    ['.hx-agents-pill', {}],
  ];
  const supported = (() => {
    const b = navigator.userAgentData && navigator.userAgentData.brands;
    if (b) return b.some((x) => /Chromium|Google Chrome|Microsoft Edge/i.test(x.brand));
    return /Chrome\//.test(navigator.userAgent);
  })();
  const calm = () => matchMedia('(max-width: 640px), (prefers-reduced-motion: reduce), (prefers-reduced-transparency: reduce)').matches;

  const filters = new Map();
  let defs = null, nextId = 0;
  const resolveRadius = (c, w, h) => { const v = parseFloat(c) || 0; return c.trim().endsWith('%') ? (v / 100) * Math.min(w, h) : v; };

  function ensureDefs() {
    if (!defs || !defs.isConnected) {
      const ns = 'http://www.w3.org/2000/svg';
      defs = document.createElementNS(ns, 'svg');
      defs.setAttribute('width', '0'); defs.setAttribute('height', '0'); defs.setAttribute('aria-hidden', 'true');
      defs.style.position = 'fixed'; defs.style.pointerEvents = 'none';
      defs.appendChild(document.createElementNS(ns, 'defs'));
      document.body.appendChild(defs);
    }
    return defs.querySelector('defs');
  }

  // The displacement field (pure math, no DOM): also the body of the worker below, so keep it
  // self-contained. Returns the map's RGBA pixels and the displacement scale.
  function fieldPixels(w, h, radius, pageW, pageH, cfg, SUPERSAMPLE, MAX_MAP_EDGE) {
    const clampByte = (v) => Math.max(0, Math.min(255, Math.round(v)));
    const ss = Math.max(0.25, Math.min(SUPERSAMPLE, MAX_MAP_EDGE / Math.max(w, h)));
    const bw = Math.max(1, Math.round(w * ss)), bh = Math.max(1, Math.round(h * ss));
    const r = radius * ss, minDim = Math.min(w, h);
    const dx = new Float32Array(bw * bh), dy = new Float32Array(bw * bh);
    let maxAbs = 0;
    for (let py = 0; py < bh; py++) {
      for (let px = 0; px < bw; px++) {
        const cx = (px + 0.5) / bw, cy = (py + 0.5) / bh;
        const tx = Math.abs(px + 0.5 - bw / 2) - (bw / 2 - r);
        const ty = Math.abs(py + 0.5 - bh / 2) - (bh / 2 - r);
        const outside = Math.hypot(Math.max(tx, 0), Math.max(ty, 0));
        const inside = Math.min(Math.max(tx, ty), 0);
        const distPx = Math.max(-(outside + inside - r), 0) / ss;
        const edgeFall = Math.exp(-distPx * cfg.edgeDistance);
        const rimFall = Math.exp(-distPx * cfg.rimDistance);
        const baseFall = 1 - Math.exp(-distPx * cfg.baseDistance);
        const total = (cfg.warp ? baseFall * cfg.baseIntensity : 0) + edgeFall * cfg.edgeIntensity + rimFall * cfg.rimIntensity;
        let nx = cx - 0.5, ny = cy - 0.5;
        const len = Math.hypot(nx, ny);
        if (len > 0) { nx /= len; ny /= len; }
        const cornerNorm = Math.max(Math.min(cx, 1 - cx), Math.min(cy, 1 - cy)) * minDim;
        const corner = Math.exp(-cornerNorm * 0.3) * cfg.cornerBoost;
        const ripple = Math.sin((distPx / minDim) * 25) * cfg.rippleEffect * rimFall;
        const fx = (nx * (total + corner) - ny * ripple) * pageW;
        const fy = (ny * (total + corner) + nx * ripple) * pageH;
        const i = py * bw + px;
        dx[i] = fx; dy[i] = fy;
        maxAbs = Math.max(maxAbs, Math.abs(fx), Math.abs(fy));
      }
    }
    const scale = Math.max(maxAbs * 2, 1e-4);
    const bias = scale * (128 / 255 - 0.5);  // feDisplacementMap's neutral is 0.5, not 128/255
    const d = new Uint8ClampedArray(bw * bh * 4);
    for (let i = 0; i < bw * bh; i++) {
      d[i * 4] = clampByte(255 * (0.5 + (dx[i] - bias) / scale));
      d[i * 4 + 1] = clampByte(255 * (0.5 + (dy[i] - bias) / scale));
      d[i * 4 + 2] = 128; d[i * 4 + 3] = 255;
    }
    return { d, bw, bh, scale };
  }
  // Main-thread fallback (no Worker/OffscreenCanvas): same result, built in place.
  function buildMap(w, h, radius, pageW, pageH, cfg) {
    const { d, bw, bh, scale } = fieldPixels(w, h, radius, pageW, pageH, cfg, SUPERSAMPLE, MAX_MAP_EDGE);
    const canvas = document.createElement('canvas');
    canvas.width = bw; canvas.height = bh;
    const ctx = canvas.getContext('2d');
    const img = ctx.createImageData(bw, bh);
    img.data.set(d);
    ctx.putImageData(img, 0, 0);
    return { url: canvas.toDataURL('image/png'), scale };
  }

  // Maps are built in a worker so the per-pixel math and the PNG encode (hundreds of ms for the
  // composer on a busy machine, the biggest single cost of Tabbie's own scripts during start-up)
  // never block the page. One worker, made on first use; any failure falls back to buildMap().
  let worker = null, workerSeq = 0;
  const pending = new Map();
  function getWorker() {
    if (worker !== null) return worker;
    worker = false;
    try {
      if (typeof Worker !== 'function' || typeof OffscreenCanvas !== 'function') return worker;
      const src = `const fieldPixels = ${fieldPixels.toString()};
        onmessage = async (ev) => {
          const { id, a } = ev.data;
          try {
            const { d, bw, bh, scale } = fieldPixels(...a);
            const c = new OffscreenCanvas(bw, bh);
            c.getContext('2d').putImageData(new ImageData(d, bw, bh), 0, 0);
            const url = new FileReaderSync().readAsDataURL(await c.convertToBlob({ type: 'image/png' }));
            postMessage({ id, url, scale });
          } catch (e) { postMessage({ id, error: String(e) }); }
        };`;
      const blobUrl = URL.createObjectURL(new Blob([src], { type: 'text/javascript' }));
      worker = new Worker(blobUrl);
      URL.revokeObjectURL(blobUrl);
      worker.onmessage = (ev) => {
        const p = pending.get(ev.data.id);
        if (!p) return;
        pending.delete(ev.data.id);
        if (ev.data.error) p.reject(new Error(ev.data.error)); else p.resolve({ url: ev.data.url, scale: ev.data.scale });
      };
      worker.onerror = () => {
        for (const p of pending.values()) p.reject(new Error('glass worker failed'));
        pending.clear();
        worker = false;
      };
    } catch (_) { worker = false; }
    return worker;
  }
  function buildMapAsync(w, h, radius, pageW, pageH, cfg) {
    const wk = getWorker();
    if (!wk) return Promise.resolve(buildMap(w, h, radius, pageW, pageH, cfg));
    const id = ++workerSeq;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      wk.postMessage({ id, a: [w, h, radius, pageW, pageH, cfg, SUPERSAMPLE, MAX_MAP_EDGE] });
    }).catch(() => buildMap(w, h, radius, pageW, pageH, cfg));
  }

  // Recently built maps, by key: the composer grows and shrinks between a few heights as you type,
  // and each map costs tens of milliseconds (more on a slow machine), so don't build one twice.
  const maps = new Map();     // key -> built map
  const building = new Map(); // key -> Promise of a map
  function mapFor(key, w, h, radius, pageW, pageH, cfg) {
    const m = maps.get(key);
    if (m) { maps.delete(key); maps.set(key, m); return Promise.resolve(m); }
    let p = building.get(key);
    if (!p) {
      p = buildMapAsync(w, h, radius, pageW, pageH, cfg).then((built) => {
        building.delete(key);
        maps.set(key, built);
        if (maps.size > 12) maps.delete(maps.keys().next().value);
        return built;
      });
      building.set(key, p);
    }
    return p;
  }
  function acquire(key, w, h, radius, pageW, pageH, cfg, map) {
    let e = filters.get(key);
    if (e && e.node.isConnected) { e.refs++; return e; }
    if (e) filters.delete(key);
    const { url, scale } = map;
    const ns = 'http://www.w3.org/2000/svg';
    const id = `hx-glass-${nextId++}`;
    const f = document.createElementNS(ns, 'filter');
    f.setAttribute('id', id);
    const m = scale / 2 + 3 * cfg.blurRadius * BLUR_STD_PER_RADIUS;
    const mx = (m / w) * 100, my = (m / h) * 100;
    f.setAttribute('x', `${-mx}%`); f.setAttribute('y', `${-my}%`);
    f.setAttribute('width', `${100 + 2 * mx}%`); f.setAttribute('height', `${100 + 2 * my}%`);
    f.setAttribute('color-interpolation-filters', 'sRGB');
    const im = document.createElementNS(ns, 'feImage');
    im.setAttribute('href', url); im.setAttribute('x', '0'); im.setAttribute('y', '0');
    im.setAttribute('width', String(w)); im.setAttribute('height', String(h));
    im.setAttribute('preserveAspectRatio', 'none'); im.setAttribute('result', 'map');
    const dm = document.createElementNS(ns, 'feDisplacementMap');
    dm.setAttribute('in', 'SourceGraphic'); dm.setAttribute('in2', 'map'); dm.setAttribute('scale', String(scale));
    dm.setAttribute('xChannelSelector', 'R'); dm.setAttribute('yChannelSelector', 'G'); dm.setAttribute('result', 'displaced');
    const bl = document.createElementNS(ns, 'feGaussianBlur');
    bl.setAttribute('in', 'displaced'); bl.setAttribute('stdDeviation', String(cfg.blurRadius * BLUR_STD_PER_RADIUS));
    f.append(im, dm, bl);
    ensureDefs().appendChild(f);
    e = { id, node: f, refs: 1 };
    filters.set(key, e);
    return e;
  }
  function release(key) {
    const e = key && filters.get(key);
    if (e && --e.refs <= 0) { filters.delete(key); e.node.remove(); }
  }

  // one record per glass element: its observer, its filter key
  const live = new Map();
  function rebuild(el, rec) {
    if (!el.isConnected) return;
    const w = Math.round(el.offsetWidth), h = Math.round(el.offsetHeight);
    if (w < 2 || h < 2) return;
    const radius = Math.min(resolveRadius(getComputedStyle(el).borderTopLeftRadius, w, h), Math.min(w, h) / 2);
    const cfg = { ...PRESET, ...rec.cfg };
    const key = [w, h, radius, innerWidth, innerHeight, JSON.stringify(cfg)].join('|');
    if (key === rec.key || key === rec.want) return;
    rec.want = key;
    const pageW = innerWidth, pageH = innerHeight;
    mapFor(key, w, h, radius, pageW, pageH, cfg).then((map) => {
      // Only apply the newest size this element asked for, and only while it is still glass.
      if (rec.want !== key || live.get(el) !== rec || !el.isConnected) return;
      rec.want = null;
      release(rec.key);
      const e = acquire(key, w, h, radius, pageW, pageH, cfg, map);
      rec.key = key;
      el.style.setProperty('backdrop-filter', `url(#${e.id})`, 'important');
      el.style.setProperty('-webkit-backdrop-filter', `url(#${e.id})`, 'important');
    }).catch(() => {});
  }
  // Maps are built when the page is idle and the element's size has settled, never while the app is
  // starting: building them synchronously on attach (and again on every resize while the layout
  // settles) cost the first load a good half second. Until then glass.css's frosted look shows.
  // setTimeout, not requestAnimationFrame: rAF stalls in hidden tabs.
  const idle = (fn) => (window.requestIdleCallback ? requestIdleCallback(fn, { timeout: 1500 }) : setTimeout(fn, 300));
  function later(el, rec, ms) {
    clearTimeout(rec.t);
    rec.t = setTimeout(() => idle(() => rebuild(el, rec)), ms);
  }
  function attach(el, cfg) {
    if (live.has(el)) return;
    const rec = { cfg, key: null, want: null, t: 0, ro: null };
    rec.ro = new ResizeObserver(() => later(el, rec, rec.key ? 120 : 400));
    rec.ro.observe(el);
    live.set(el, rec);
    later(el, rec, 400);
  }
  function detach(el) {
    const rec = live.get(el);
    if (!rec) return;
    rec.ro.disconnect(); clearTimeout(rec.t); release(rec.key);
    el.style.removeProperty('backdrop-filter'); el.style.removeProperty('-webkit-backdrop-filter');
    live.delete(el);
  }
  function scan() {
    const want = root.classList.contains('hx-glass') && supported && !calm();
    for (const el of [...live.keys()]) if (!want || !el.isConnected) detach(el);
    if (!want) return;
    for (const [sel, cfg] of TARGETS) document.querySelectorAll(sel).forEach((el) => attach(el, cfg));
  }
  let rt = 0;
  addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { for (const [el, rec] of live) rebuild(el, rec); scan(); }, 180); }, { passive: true });

  // ── Settings › Appearance › Liquid glass ─────────────────────────────────────────────────────────
  function setOn(on) {
    try { if (on) localStorage.removeItem(KEY); else localStorage.setItem(KEY, 'off'); } catch (_) {}
    root.classList.toggle('hx-glass', on);
    scan();
    paintSwitch();
  }
  function paintSwitch() {
    const b = document.querySelector('.hx-glass-set button[role="switch"]');
    if (b) b.setAttribute('aria-checked', String(root.classList.contains('hx-glass')));
  }
  function settingsRow() {
    const pane = document.getElementById('settingsPaneAppearance');
    if (!pane || pane.querySelector('.hx-glass-set')) return;
    const anchor = document.getElementById('settingsFontSize');
    const field = anchor && anchor.closest('.settings-field');
    const row = document.createElement('div');
    row.className = 'settings-field hx-glass-set';
    row.innerHTML = `<label><span>Liquid glass</span><button type="button" role="switch" aria-checked="${root.classList.contains('hx-glass')}" aria-label="Liquid glass"><i class="hx-switch" aria-hidden="true"></i></button></label>
      <div class="hx-glass-desc">Frosted, light-bending glass on the composer, menus, cards and floating buttons. Turn off for solid surfaces.</div>`;
    row.querySelector('label').addEventListener('click', (e) => { e.preventDefault(); setOn(!root.classList.contains('hx-glass')); });
    if (field) field.after(row); else pane.appendChild(row);
  }

  void settingsRow;
  function sync() { scan(); const old = document.querySelector('.hx-glass-set'); if (old) old.remove(); }
  sync();
  if (window.hxDom) window.hxDom.on(sync); else setInterval(sync, 1500);
  matchMedia('(max-width: 640px)').addEventListener('change', scan);
  window.hxGlass = { on: () => setOn(true), off: () => setOn(false), isOn: () => root.classList.contains('hx-glass') };
})();
