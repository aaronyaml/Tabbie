/* Tabbie: attachments (plain JS, no build step). Pairs with attach-tray.css.
 *  1. Composer tray: what you attach sits inside the composer's glass as one row of square tiles (pictures and
 *     videos centre-cropped, other files an icon, name and type), scrolling left/right; three in view on phones.
 *  2. HEIC/HEIF photos preview like any picture. Safari decodes them; everywhere else the server sends a JPEG of
 *     the photo (?preview=jpeg, or POST api/heic-preview for one not uploaded yet: webui-patches/0009).
 *  3. The image viewer pages through every picture in the chat: swipe left/right, the arrow keys or the
 *     chevrons. While it's open, swipes stay in it (the phone drawer doesn't open or close under it).
 */
(() => {
  'use strict';
  if (window.__hxAttachTray) return;
  window.__hxAttachTray = true;

  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const HEIC = /\.(heic|heif)$/i;
  const IMG = /\.(png|jpe?g|gif|webp|bmp|ico|avif|heic|heif)$/i;
  const VID = /\.(mp4|m4v|mov|webm|ogv)$/i;
  const AUD = /\.(mp3|m4a|wav|aac|ogg|oga|opus|flac)$/i;
  const SVG_RX = /\.svg$/i;
  const extOf = (n) => ((/\.([A-Za-z0-9]{1,8})$/.exec(n || '') || [])[1] || '').toLowerCase();

  // ── HEIC ────────────────────────────────────────────────────────────────
  // Can this browser draw HEIC itself? (an 8×8 HEIC: Safari yes, Chrome no)
  const TINY = 'data:image/heic;base64,AAAAJGZ0eXBoZWljAAAAAG1pZjFNaVBybWlhZk1pSEJoZWljAAABhm1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAHBpY3QAAAAAAAAAAAAAAAAAAAAAJGRpbmYAAAAcZHJlZgAAAAAAAAABAAAADHVybCAAAAABAAAADnBpdG0AAAAAAAEAAAAjaWluZgAAAAAAAQAAABVpbmZlAgAAAAABAABodmMxAAAAAOZpcHJwAAAAxWlwY28AAAATY29scm5jbHgAAgACAAaAAAAADGNsbGkAywBAAAAAFGlzcGUAAAAAAAAACAAAAAgAAAAJaXJvdAAAAAAQcGl4aQAAAAADCAgIAAAAcWh2Y0MBA3AAAACwAAAAAAAe8AD8/fj4AAALA6AAAQAXQAEMAf//A3AAAAMAsAAAAwAAAwAecCShAAEAI0IBAQNwAAADALAAAAMAAAMAHqAUIEHAmw7iHuRZVNwICBgCogABAAlEAcBhcshAUyQAAAAZaXBtYQAAAAAAAAABAAEGgQIDBYaEAAAAHmlsb2MAAAAARAAAAQABAAAAAQAAAboAAAA1AAAAAW1kYXQAAAAAAAAARQAAADEoAa+jSRr08AvrB4RRnfUK9776nwSeg1+Gp2OYEQ1jPMJLFy6WBxfVRHQ2bSluIjsc';
  let native = null; // null until known
  const nativeReady = new Promise((res) => {
    let forced = null;
    try { forced = localStorage.getItem('hx-heic-native'); } catch (_) {}
    if (forced === '0' || forced === '1') { native = forced === '1'; res(native); return; }
    const im = new Image();
    im.onload = () => { native = im.naturalWidth > 0; res(native); };
    im.onerror = () => { native = false; res(false); };
    im.src = TINY;
    setTimeout(() => { if (native === null) { native = false; res(false); } }, 1500);
  });
  const pathOf = (u) => { try { return new URL(u, location.href).searchParams.get('path') || ''; } catch (_) { return ''; } };
  const isHeicUrl = (u) => /api\/(media|file\/raw)\?/.test(u || '') && HEIC.test(pathOf(u));
  const previewUrl = (u) => (/[?&]preview=jpeg/.test(u) ? u : u + (u.includes('?') ? '&' : '?') + 'preview=jpeg');
  // a server URL for a HEIC photo -> what this browser can draw
  const heicUrl = (u) => (isHeicUrl(u) && native === false ? previewUrl(u) : u);
  // An <img> of a HEIC file that failed (the browser can't decode it): ask for the JPEG preview instead.
  document.addEventListener('error', (e) => {
    const el = e.target;
    if (!el || el.tagName !== 'IMG') return;
    const src = el.getAttribute('src') || '';
    if (!isHeicUrl(src) || /[?&]preview=jpeg/.test(src)) return;
    native = false;
    el.src = previewUrl(src);
  }, true);
  // Images added while we already know the answer start on the preview (no failed request first).
  new MutationObserver((recs) => {
    if (native !== false) return;
    for (const r of recs) for (const n of r.addedNodes) {
      if (n.nodeType !== 1) continue;
      const list = n.tagName === 'IMG' ? [n] : n.querySelectorAll ? n.querySelectorAll('img[src*="heic" i], img[src*="heif" i]') : [];
      for (const im of list) { const s = im.getAttribute('src') || ''; if (isHeicUrl(s) && !/[?&]preview=jpeg/.test(s)) im.setAttribute('src', previewUrl(s)); }
    }
  }).observe(document.documentElement, { childList: true, subtree: true });

  // upstream decides "is it a picture" by file name: HEIC is one
  function patchKind() {
    const orig = window._mediaKindForName;
    if (typeof orig !== 'function') return false;
    if (orig.__hx) return true;
    const k = function (name) { const r = orig.apply(this, arguments); return r || (HEIC.test(String(name || '').split('?')[0]) ? 'image' : r); };
    k.__hx = true;
    window._mediaKindForName = k;
    return true;
  }

  // a picked HEIC that isn't uploaded yet: the server converts the bytes (cached per file)
  const local = new WeakMap(); // File -> Promise<url|null>
  function localHeic(f) {
    if (!local.has(f)) {
      local.set(f, nativeReady.then((ok) => {
        if (ok) return URL.createObjectURL(f);
        return fetch(new URL('api/heic-preview', document.baseURI || location.href).href, {
          method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/octet-stream' }, body: f,
        }).then((r) => (r.ok ? r.blob() : null)).then((b) => (b ? URL.createObjectURL(b) : null)).catch(() => null);
      }));
    }
    return local.get(f);
  }

  // ── composer tray ───────────────────────────────────────────────────────
  const X = '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
  const PLAY = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.4-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/></svg>';
  const fileIcon = (name) => {
    const e = extOf(name);
    if (e === 'pdf') return 'Pdf02Icon';
    if (AUD.test(name)) return 'FileAudioIcon';
    if (/^(zip|7z|rar|tar|gz|tgz|bz2|xz)$/.test(e)) return 'FileZipIcon';
    if (/^(csv|tsv|xls|xlsx)$/.test(e)) return 'FileSpreadsheetIcon';
    if (/^(json|ya?ml|toml|xml|html?|css|m?js|jsx|tsx?|py|rb|go|rs|sh|swift|kt|java|c|h|cpp|sql|diff|patch)$/.test(e)) return 'FileCodeIcon';
    return 'FileTextIcon';
  };
  const kindOfFile = (f) => (IMG.test(f.name) || SVG_RX.test(f.name) || /^image\//.test(f.type || '') ? 'image' : VID.test(f.name) || /^video\//.test(f.type || '') ? 'video' : 'file');
  let urls = [];
  function renderTray() {
    const tray = document.getElementById('attachTray');
    if (!tray) return;
    urls.forEach((u) => { try { URL.revokeObjectURL(u); } catch (_) {} });
    urls = [];
    let files = [];
    try { files = (S && S.pendingFiles) || []; } catch (_) {}
    tray.classList.add('hx-tray');
    tray.classList.toggle('has-files', files.length > 0);
    tray.innerHTML = '';
    try { if (typeof updateSendBtn === 'function') updateSendBtn(); } catch (_) {}
    if (!files.length) return;
    const strip = document.createElement('div');
    strip.className = 'hx-tray-strip';
    strip.setAttribute('role', 'list');
    strip.setAttribute('aria-label', 'Attached files');
    files.forEach((f, i) => {
      const kind = kindOfFile(f);
      const tile = document.createElement('div');
      tile.className = `attach-chip hx-tile hx-tile--${kind}`;
      tile.setAttribute('role', 'listitem');
      const name = esc(f.name);
      if (kind === 'image' && HEIC.test(f.name)) {
        tile.innerHTML = `<span class="hx-tile-wait" aria-hidden="true"></span>`;
        localHeic(f).then((u) => {
          if (!tile.isConnected) return;
          if (!u) { tile.className = 'attach-chip hx-tile hx-tile--file'; tile.innerHTML = fileTile(f.name); addX(tile, f, i); return; }
          tile.innerHTML = `<img class="attach-thumb" src="${esc(u)}" alt="${name}" title="${name}" draggable="false">`;
          addX(tile, f, i);
        });
      } else if (kind === 'image') {
        const u = URL.createObjectURL(f); urls.push(u);
        tile.innerHTML = `<img class="attach-thumb${SVG_RX.test(f.name) ? ' attach-thumb--svg' : ''}" src="${esc(u)}" alt="${name}" title="${name}" draggable="false">`;
      } else if (kind === 'video') {
        const u = URL.createObjectURL(f); urls.push(u);
        tile.innerHTML = `<video muted playsinline preload="metadata" src="${esc(u)}#t=0.1" aria-label="${name}"></video><span class="hx-tile-play" aria-hidden="true">${PLAY}</span>`;
      } else { tile.innerHTML = fileTile(f.name); if (extOf(f.name) === 'pdf') tile.setAttribute('data-pdf', ''); }
      addX(tile, f, i);
      strip.appendChild(tile);
    });
    tray.appendChild(strip);
    // a newly added file is the last tile: bring it into view
    requestAnimationFrame(() => { if (strip.scrollWidth > strip.clientWidth) strip.scrollTo({ left: strip.scrollWidth, behavior: files.length > 3 ? 'smooth' : 'auto' }); });
  }
  function fileTile(n) {
    const e = extOf(n).toUpperCase() || 'FILE';
    return `<span class="hx-tile-doc"><span class="hx-tile-ic">${icon(fileIcon(n), 26)}</span>
      <span class="hx-tile-nm" title="${esc(n)}">${esc(n.replace(/\.[^.]+$/, ''))}</span><span class="hx-tile-ext">${esc(e)}</span></span>`;
  }
  function addX(tile, f, i) {
    if (tile.querySelector('.hx-tile-x')) return;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'hx-tile-x';
    b.setAttribute('aria-label', 'Remove ' + f.name);
    b.innerHTML = X;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      try { const k = S.pendingFiles.indexOf(f); S.pendingFiles.splice(k >= 0 ? k : i, 1); } catch (_) {}
      window.renderTray();
    });
    tile.appendChild(b);
  }
  function patchTray() {
    if (typeof window.renderTray !== 'function') return false;
    if (window.renderTray.__hx) return true;
    renderTray.__hx = true;
    window.renderTray = renderTray;
    try { if (S && S.pendingFiles && S.pendingFiles.length) renderTray(); } catch (_) {}
    return true;
  }

  // ── image viewer: the whole chat's pictures, swipe between them ─────────
  const shownImg = (im) => !!(im && im.src && im.getClientRects().length && !im.closest('.hx-hidden'));
  function gallery(from) {
    const tray = from.closest('.attach-tray');
    const scope = tray || document.getElementById('messages') || document.body;
    const sel = tray ? '.attach-thumb' : '.msg-media-img, .hx-uploads .hx-file[data-kind="image"] img';
    return [...scope.querySelectorAll(sel)].filter(shownImg).filter((im) => !im.closest('.hx-file--missing'));
  }
  function patchLightbox() {
    if (typeof window._openImgLightboxWithNav !== 'function' || typeof window._navigateLightbox !== 'function') return false;
    if (window._openImgLightbox && window._openImgLightbox.__hx) return true;
    const open = function (imgEl) {
      if (!imgEl || !imgEl.src) return;
      let list = gallery(imgEl);
      let i = list.indexOf(imgEl);
      if (i < 0) { list = [imgEl]; i = 0; }
      const before = new Set(document.querySelectorAll('.img-lightbox'));
      window._openImgLightboxWithNav(imgEl.currentSrc || imgEl.src, imgEl.alt || '', list.length > 1 ? list : [], i);
      const lb = [...document.querySelectorAll('.img-lightbox')].find((x) => !before.has(x));
      if (lb) dress(lb);
    };
    open.__hx = true;
    window._openImgLightbox = open;
    return true;
  }
  const atFit = (lb) => { const z = lb._zoom; return !z || !z.fitScale || Math.abs(z.scale - z.fitScale) <= z.fitScale * 0.02; };
  function go(lb, dir) {
    const imgs = lb._navImages;
    if (!imgs) return false;
    const n = lb._navIndex + dir;
    if (n < 0 || n >= imgs.length) return false;
    window._navigateLightbox(lb, dir);
    const c = lb.querySelector('.img-lightbox-canvas') || lb.querySelector('img');
    if (c) { c.classList.remove('hx-lb-in-l', 'hx-lb-in-r'); void c.offsetWidth; c.classList.add(dir > 0 ? 'hx-lb-in-r' : 'hx-lb-in-l'); }
    edges(lb);
    return true;
  }
  function edges(lb) {
    const imgs = lb._navImages;
    lb.classList.toggle('hx-lb-first', !imgs || lb._navIndex === 0);
    lb.classList.toggle('hx-lb-last', !imgs || lb._navIndex === imgs.length - 1);
  }
  function dress(lb) {
    lb.classList.add('hx-lb');
    edges(lb);
    // the chevrons, the arrow keys (upstream) and the counter go through go() so the slide plays too
    lb.querySelectorAll('.img-lightbox-nav').forEach((b) => {
      b.innerHTML = icon(b.classList.contains('img-lightbox-nav-prev') ? 'ArrowLeft01Icon' : 'ArrowRight01Icon', 22) || b.innerHTML;
      b.onclick = (e) => { e.stopPropagation(); go(lb, b.classList.contains('img-lightbox-nav-prev') ? -1 : 1); };
    });
    const vp = lb.querySelector('.img-lightbox-viewport') || lb;
    let g = null;
    // Every touch inside stays inside: the phone drawer's swipe (apple-skin.js, on window) never sees it.
    const stop = (e) => e.stopPropagation();
    // One finger at fit size: sideways pages through the chat's pictures (when there are several); any other
    // direction (up, down, diagonal, or sideways with just one picture) picks the picture up, it follows the
    // finger and the backdrop fades; let go far or fast enough and it flies off that way and the viewer closes.
    lb.addEventListener('touchstart', (e) => {
      stop(e);
      try { _pwaSidebarSwipe = null; } catch (_) {}
      if (e.touches.length !== 1 || !atFit(lb) || (e.target.closest && e.target.closest('button'))) { g = null; return; }
      g = { x: e.touches[0].clientX, y: e.touches[0].clientY, dx: 0, dy: 0, mode: '', t: performance.now(), lt: performance.now(), lx: e.touches[0].clientX, ly: e.touches[0].clientY, vx: 0, vy: 0 };
    }, { passive: true });
    lb.addEventListener('touchmove', (e) => {
      stop(e);
      if (!g) return;
      if (e.touches.length !== 1 || !atFit(lb)) { g = null; vp.style.transform = ''; lb.style.removeProperty('--hx-lb-fade'); return; }
      const t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
      if (!g.mode) {
        if (Math.hypot(dx, dy) < 10) return;
        const many = lb._navImages && lb._navImages.length > 1;
        g.mode = many && Math.abs(dx) > Math.abs(dy) * 1.4 ? 'page' : 'fling';
        vp.style.transition = 'none';
        if (g.mode === 'fling') lb.classList.add('hx-lb-flinging');
      }
      const now = performance.now(), dt = Math.max(1, now - g.lt);
      g.vx = (t.clientX - g.lx) / dt; g.vy = (t.clientY - g.ly) / dt; g.lx = t.clientX; g.ly = t.clientY; g.lt = now;
      g.dx = dx; g.dy = dy;
      if (g.mode === 'page') {
        // resist at the first and last picture
        const edge = (dx > 0 && lb._navIndex === 0) || (dx < 0 && lb._navIndex === lb._navImages.length - 1);
        vp.style.transform = `translateX(${Math.round(edge ? dx * 0.3 : dx)}px)`;
      } else {
        const d = Math.hypot(dx, dy), k = Math.min(1, d / 320);
        vp.style.transform = `translate(${Math.round(dx)}px, ${Math.round(dy)}px) scale(${(1 - k * 0.18).toFixed(3)})`;
        lb.style.setProperty('--hx-lb-fade', (1 - k * 0.75).toFixed(3));
      }
    }, { passive: true });
    const end = (e) => {
      stop(e);
      if (!g) return;
      const s = g; g = null;
      if (!s.mode) return;
      lb.__hxSwiped = performance.now();  // a swipe isn't a tap: the click that follows doesn't close the viewer
      if (s.mode === 'fling') {
        const d = Math.hypot(s.dx, s.dy), v = Math.hypot(s.vx, s.vy);
        if (d > Math.min(130, innerHeight * 0.16) || (v > 0.55 && d > 40)) {
          // off it goes, along the throw (or the drag when the finger stopped)
          const ux = (v > 0.2 ? s.vx / v : s.dx / d), uy = (v > 0.2 ? s.vy / v : s.dy / d);
          const far = Math.hypot(innerWidth, innerHeight);
          vp.style.transition = 'transform .24s cubic-bezier(.3,.6,.4,1), opacity .24s ease';
          vp.style.transform = `translate(${Math.round(s.dx + ux * far)}px, ${Math.round(s.dy + uy * far)}px) scale(.8)`;
          vp.style.opacity = '0';
          lb.style.setProperty('--hx-lb-fade', '0');
          lb.classList.add('hx-lb-gone');
          setTimeout(() => { try { _closeImgLightbox(lb); } catch (_) { lb.remove(); } }, 220);
          return;
        }
        lb.classList.remove('hx-lb-flinging');
        vp.style.transition = 'transform .28s cubic-bezier(.34,1.4,.64,1)';
        vp.style.transform = '';
        lb.style.removeProperty('--hx-lb-fade');
        return;
      }
      vp.style.transition = 'transform .22s cubic-bezier(.2,.8,.2,1)';
      vp.style.transform = '';
      const fast = Math.abs(s.dx) / Math.max(1, performance.now() - s.t) > 0.45;
      if (Math.abs(s.dx) > Math.min(90, innerWidth * 0.18) || (fast && Math.abs(s.dx) > 30)) {
        vp.style.transition = 'none';
        go(lb, s.dx < 0 ? 1 : -1);
      }
    };
    lb.addEventListener('touchend', end, { passive: true });
    lb.addEventListener('touchcancel', end, { passive: true });
    lb.addEventListener('click', (e) => { if (lb.__hxSwiped && performance.now() - lb.__hxSwiped < 400) { e.stopImmediatePropagation(); e.preventDefault(); } }, true);
    // upstream's arrow keys skip the slide: route them through go()
    if (lb._keyHandler) {
      const k = lb._keyHandler;
      document.removeEventListener('keydown', k);
      lb._keyHandler = (e) => {
        if (lb._navImages && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
          const t = e.target, tag = String((t && t.tagName) || '').toLowerCase();
          if (!(t && (t.isContentEditable || tag === 'input' || tag === 'textarea' || tag === 'select'))) { e.preventDefault(); go(lb, e.key === 'ArrowLeft' ? -1 : 1); return; }
        }
        k(e);
      };
      document.addEventListener('keydown', lb._keyHandler);
    }
  }
  // the edge swipe that opens the drawer (boot.js, window capture) ignores touches that start in a viewer
  document.addEventListener('touchstart', (e) => {
    if (e.target && e.target.closest && e.target.closest('.img-lightbox, .hx-viewer:not([hidden])')) { try { _pwaSidebarSwipe = null; } catch (_) {} }
  }, { capture: true, passive: true });

  window.hxHeic = { is: (n) => HEIC.test(n || ''), url: heicUrl, preview: previewUrl, ready: nativeReady, native: () => native, local: localHeic };
  window.hxGallery = { open: (im) => window._openImgLightbox && window._openImgLightbox(im), dress };

  function boot() {
    const done = [patchKind(), patchTray(), patchLightbox()];
    return done.every(Boolean);
  }
  if (!boot()) { const t = setInterval(() => { if (boot()) clearInterval(t); }, 200); setTimeout(() => clearInterval(t), 20000); }
})();
