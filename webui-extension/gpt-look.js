/* Tabbie: the ChatGPT-app look (plain JS, no build step). Pairs with gpt-look.css, loaded last.
 * Shapes and layout only; upstream and the other extensions keep every action and all the data.
 *   composer   html.gx-empty while there's nothing to send: one slim pill (+ · "Ask anything" · mic).
 *              With text it grows into the card: + · model and effort ("Opus Latest Medium") · mic · send.
 *   + menu     Take photo (phones) · Choose files · Workspace (the chip's own picker) · Files panel.
 *              The workspace chip itself is gone from the bar.
 *   drawer     (phones) big top rows, a plain list, and floating "New" + search / settings buttons.
 *   search     (phones) a full-screen sheet: recent chats, then title and message matches as you type
 *              (upstream's /api/sessions/search), with the search field and a round close at the bottom.
 *   settings   (phones) an index of grouped rows with chevrons; a row opens that section, its round
 *              back button returns to the index.
 *   home       a centred two-line greeting.
 */
(() => {
  'use strict';
  if (window.__gxLook) return;
  window.__gxLook = true;

  const root = document.documentElement;
  root.classList.add('hx-gpt');
  const $ = (s, r) => (r || document).querySelector(s);
  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const phone = () => matchMedia('(max-width: 640px)').matches;
  const panelNow = () => { try { return typeof _currentPanel !== 'undefined' ? _currentPanel : 'chat'; } catch (_) { return 'chat'; } };
  const PLACEHOLDER = 'Ask anything';
  // upstream writes "Message Tabbie…" into the box on load, on every name refresh and whenever the box empties
  // (its busy hint); catch it at the setter so it never paints, not even for a frame
  const IDLE_PH = /^(Message\s.*|Enter = .*)$/;
  function lockPlaceholder() {
    const m = document.getElementById('msg');
    if (!m || m.__gxPh) return;
    m.__gxPh = true;
    const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'placeholder');
    if (d && d.set) {
      Object.defineProperty(m, 'placeholder', { configurable: true, enumerable: true,
        get() { return d.get.call(this); },
        set(v) { d.set.call(this, IDLE_PH.test(String(v)) ? PLACEHOLDER : v); } });
    }
    const sa = m.setAttribute;
    m.setAttribute = function (n, v) { return sa.call(this, n, String(n).toLowerCase() === 'placeholder' && IDLE_PH.test(String(v)) ? PLACEHOLDER : v); };
    if (IDLE_PH.test(m.placeholder) || !m.placeholder) d.set.call(m, PLACEHOLDER);
  }
  lockPlaceholder();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', lockPlaceholder, { once: true });

  // ── composer: pill, focused card, typed card ────────────────────────────
  // html.gx-empty   nothing to send (no text, no files)
  // html.gx-focus   the composer has focus (phones: the card is a little wider)
  // html.gx-pill    phones, empty and not focused: the slim pill (+ · "Ask anything" · mic)
  // Focusing the pill puts the caret at the start of "Ask anything", then morphs it into the card: the text
  // rises above the +, "Opus Latest" comes in and the box turns from a pill into a wider squircle. Typing
  // brings the send button in (composer-mic.css). Leaving it empty goes back to the pill; leaving it with
  // text keeps the card, a touch narrower, with send.
  function pending() { try { return !!(typeof S !== 'undefined' && S && S.pendingFiles && S.pendingFiles.length); } catch (_) { return false; } }
  const box = () => $('#composerBox');
  let boxTouch = 0, blurTimer = 0;
  function focused() {
    const b = box(), a = document.activeElement;
    if (!b) return false;
    if (a && a.id === 'msg') return true;
    // a tap on the +, the model or the mic blurs the text box first: hold the card until that tap lands,
    // so the button doesn't move away under the finger
    return Date.now() - boxTouch < 450;
  }
  const MORPH = ['#msg', '#btnAttach', '#btnMic', '#hxModelChip'];
  const RIGHT = new Set(['#btnMic']);
  function snap() {
    const b = box();
    if (!b) return null;
    const br = b.getBoundingClientRect();
    const out = { box: br, els: {} };
    MORPH.forEach((s) => {
      const e = $(s, b);
      const r = e && e.getClientRects().length ? e.getBoundingClientRect() : null;
      if (r) out.els[s] = { x: RIGHT.has(s) ? r.right - br.right : r.left - br.left, y: r.top - br.top, w: r.width };
    });
    return out;
  }
  let morphing = null;
  function morph(from) {
    const b = box();
    if (!b || !from || matchMedia('(prefers-reduced-motion: reduce)').matches || !b.animate) return;
    const to = snap();
    if (!to || Math.abs(to.box.height - from.box.height) < 2) return;
    if (morphing) morphing.forEach((a) => a.cancel());
    const ease = 'cubic-bezier(.32,.72,0,1)', dur = 340;
    const anims = [];
    root.classList.add('gx-morph');
    anims.push(b.animate([{ height: `${from.box.height}px` }, { height: `${to.box.height}px` }], { duration: dur, easing: ease }));
    Object.keys(to.els).forEach((s) => {
      const e = $(s, b), a = from.els[s], z = to.els[s];
      if (a) {
        const dx = a.x - z.x, dy = a.y - z.y;
        if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) anims.push(e.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], { duration: dur, easing: ease }));
      } else {
        // new in the card (the model): fades up into place once the box has grown a little
        anims.push(e.animate([{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], { duration: 260, delay: 90, easing: ease, fill: 'backwards' }));
      }
    });
    morphing = anims;
    // a page that draws no frames (backgrounded, or a hidden test tab) never advances the animations: end them
    // on a timer so the composer can't stay stuck on its first frame
    setTimeout(() => { if (morphing === anims) anims.forEach((x) => { try { x.finish(); } catch (_) {} }); }, dur + 260);
    Promise.all(anims.map((x) => x.finished)).catch(() => {}).then(() => {
      if (morphing !== anims) return;
      morphing = null;
      root.classList.remove('gx-morph');
    });
  }
  function syncEmpty() {
    const msg = $('#msg');
    if (!msg) return;
    const empty = !msg.value.trim() && !pending();
    const foc = focused();
    const pill = phone() && empty && !foc;
    const changed = root.classList.contains('gx-pill') !== pill || root.classList.contains('gx-focus') !== foc;
    const before = changed && phone() && root.classList.contains('gx-pill') !== pill ? snap() : null;
    if (root.classList.contains('gx-empty') !== empty) root.classList.toggle('gx-empty', empty);
    if (root.classList.contains('gx-focus') !== foc) root.classList.toggle('gx-focus', foc);
    if (root.classList.contains('gx-pill') !== pill) {
      root.classList.toggle('gx-pill', pill);
      if (!pill) { try { if (typeof autoResize === 'function') autoResize(); } catch (_) {} }
      if (before) morph(before);
    }
    if (msg.placeholder !== PLACEHOLDER && !/^(Queue|Reply|Answer)/i.test(msg.placeholder)) msg.placeholder = PLACEHOLDER;
  }
  document.addEventListener('input', (e) => { if (e.target && e.target.id === 'msg') syncEmpty(); }, true);
  document.addEventListener('focusin', () => { clearTimeout(blurTimer); syncEmpty(); }, true);
  document.addEventListener('focusout', () => { clearTimeout(blurTimer); blurTimer = setTimeout(syncEmpty, 30); }, true);
  document.addEventListener('pointerdown', (e) => {
    const b = box();
    if (b && e.target && b.contains(e.target) && e.target.id !== 'msg' && root.classList.contains('gx-focus')) {
      boxTouch = Date.now();
      clearTimeout(blurTimer); blurTimer = setTimeout(syncEmpty, 480);
    }
  }, true);

  // ── + menu ──────────────────────────────────────────────────────────────
  let menu = null;
  function closeMenu() {
    if (!menu) return;
    const m = menu; menu = null;
    const a = $('#btnAttach'); if (a) a.setAttribute('aria-expanded', 'false');
    if (window.hxPop && window.hxPop.close) window.hxPop.close(m, () => m.remove()); else m.remove();
  }
  function wsName() {
    const el = $('#composerWorkspaceLabel') || $('#composerMobileWorkspaceLabel');
    return ((el && el.textContent) || '').replace(/\s*\(chat\)\s*$/i, '').trim() || 'General';
  }
  function camera() {
    try { return typeof _shouldOfferCameraChoice === 'function' ? _shouldOfferCameraChoice() : phone(); } catch (_) { return phone(); }
  }
  function openWorkspace() {
    if (typeof window.toggleComposerWsDropdown === 'function') { window.toggleComposerWsDropdown(); return; }
    const chip = $('#composerWorkspaceChip'); if (chip) chip.click();
  }
  function pick(input) {
    const i = $(input);
    if (!i) return;
    i.value = '';
    i.click();
  }
  function openMenu(btn) {
    closeMenu();
    const items = [];
    if (camera()) items.push({ ic: 'Camera01Icon', label: 'Take photo', go: () => pick('#cameraFileInput') });
    items.push({ ic: 'Attachment01Icon', label: camera() ? 'Choose files' : 'Add files', go: () => pick('#fileInput') });
    items.push({ ic: 'Folder01Icon', label: 'Workspace', value: wsName(), sep: true, go: openWorkspace });
    const files = $('#btnWorkspacePanelToggle');
    if (files) items.push({ ic: 'File01Icon', label: 'Workspace files', go: () => files.click() });
    menu = document.createElement('div');
    menu.className = 'hx-more-menu gx-plus-menu';
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', 'Add');
    items.forEach((x) => {
      const it = document.createElement('button');
      it.type = 'button';
      it.className = 'hx-more-item' + (x.sep ? ' hx-sep' : '');
      it.setAttribute('role', 'menuitem');
      it.dataset.gx = x.label;
      it.innerHTML = `<span class="hx-more-ic">${icon(x.ic, 18)}</span><span>${esc(x.label)}</span>`
        + (x.value ? `<span class="gx-menu-val">${esc(x.value)}</span><span class="gx-menu-chev">${icon('ArrowRight01Icon', 14)}</span>` : '');
      it.addEventListener('click', (e) => { e.stopPropagation(); closeMenu(); setTimeout(x.go, 0); });
      menu.appendChild(it);
    });
    document.body.appendChild(menu);
    if (phone()) menu.classList.add('is-sheet');
    else {
      const r = btn.getBoundingClientRect();
      menu.style.left = `${Math.round(Math.max(8, r.left))}px`;
      menu.style.top = 'auto';
      menu.style.bottom = `${Math.round(innerHeight - r.top + 8)}px`;
      menu.style.minWidth = '240px';
      menu.style.transformOrigin = 'bottom left';
    }
    btn.setAttribute('aria-expanded', 'true');
    const first = menu.querySelector('.hx-more-item');
    if (first) first.focus({ preventScroll: true });
  }
  // capture on the document: runs before upstream's own onclick on the button
  document.addEventListener('click', (e) => {
    const a = e.target.closest && e.target.closest('#btnAttach');
    if (!a) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (typeof window._dismissAttachChoice === 'function') window._dismissAttachChoice();
    if (menu) closeMenu(); else openMenu(a);
  }, true);
  document.addEventListener('pointerdown', (e) => {
    if (menu && !menu.contains(e.target) && !(e.target.closest && e.target.closest('#btnAttach'))) closeMenu();
  }, true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && menu) { e.stopPropagation(); closeMenu(); const a = $('#btnAttach'); if (a) a.focus(); } }, true);

  // ── top bar (phones, chat): one ⋯ button instead of New chat, Files and Agents ──
  // The menu: New chat, then this chat's name over Files, Agents, Pin, Archive, More (upstream's full chat
  // menu: rename, share, project, duplicate, export) and Delete. A dot on ⋯ while agents need attention.
  let more = null, moreBtn = null;
  const DOTS = (n) => `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.9"/><circle cx="12" cy="12" r="1.9"/><circle cx="19" cy="12" r="1.9"/></svg>`;
  const sess = () => { try { return (typeof S !== 'undefined' && S && S.session && S.session.session_id) ? S.session : null; } catch (_) { return null; } };
  const snapOf = (s) => { try { return ((typeof _allSessions !== 'undefined' && _allSessions) || []).find((x) => x && x.session_id === s.session_id) || s; } catch (_) { return s; } };
  const shown = (el) => !!(el && !el.hidden && el.isConnected);
  const agentsPill = () => $('.hx-agents-pill:not(.hx-files-pill)');
  function closeMore() {
    if (!more) return;
    const m = more; more = null;
    if (moreBtn) moreBtn.setAttribute('aria-expanded', 'false');
    if (window.hxPop && window.hxPop.close) window.hxPop.close(m, () => m.remove()); else m.remove();
  }
  function openMore() {
    closeMore();
    const s = sess();
    const items = [{ ic: 'Edit02Icon', label: 'New chat', go: () => { const n = $('#btnTitlebarNewChat') || $('#btnNewChat'); if (n) n.click(); } }];
    if (s) {
      const snap = snapOf(s);
      items.push({ head: (window.hxSessionTitles ? window.hxSessionTitles.title(snap) : snap.title) || 'This chat' });
      const files = $('.hx-files-pill');
      if (shown(files)) items.push({ ic: 'Image01Icon', label: 'Files', go: () => files.click() });
      items.push({ ic: 'PinIcon', label: snap.pinned ? 'Unpin' : 'Pin', go: async () => {
        const on = !snap.pinned;
        try {
          await api('/api/session/pin', { method: 'POST', body: JSON.stringify({ session_id: snap.session_id, pinned: on }) });
          snap.pinned = on; if (S.session && S.session.session_id === snap.session_id) S.session.pinned = on;
          if (typeof renderSessionList === 'function') renderSessionList();
        } catch (e) { try { showToast('Couldn\'t pin: ' + (e && e.message || e)); } catch (_) {} }
      } });
      // what used to sit behind More (copy link, share, export, new title…) is gone; the useful ones are here
      items.push({ ic: 'Edit02Icon', label: 'Rename', go: () => { if (window.gxRename) window.gxRename(snap); } });
      if (typeof _showProjectPicker === 'function') items.push({ ic: 'Folder01Icon', label: snap.project_id ? 'Move to project' : 'Add to project', go: () => _showProjectPicker(snap, moreBtn) });
      items.push({ ic: 'Copy01Icon', label: 'Duplicate', go: async () => {
        try {
          const r = await api('/api/session/duplicate', { method: 'POST', body: JSON.stringify({ session_id: snap.session_id }) });
          if (r && r.session) { await loadSession(r.session.session_id); if (typeof renderSessionList === 'function') renderSessionList(); }
        } catch (e) { try { showToast('Couldn\'t duplicate: ' + (e && e.message || e)); } catch (_) {} }
      } });
      items.push({ ic: 'Archive02Icon', label: snap.archived ? 'Unarchive' : 'Archive', go: () => { if (typeof _archiveSession === 'function') _archiveSession(snap, !snap.archived); } });
      items.push({ ic: 'Delete02Icon', label: 'Delete', danger: true, sep: true, go: () => { if (typeof deleteSession === 'function') deleteSession(snap.session_id, () => Promise.resolve()); } });
    }
    more = document.createElement('div');
    more.className = 'hx-more-menu gx-plus-menu gx-chat-menu hx-pop hx-pop-managed hx-pop-in';
    more.dataset.hxPop = '1'; // a dropdown under ⋯ (as in the ChatGPT app), not dropdowns.js's phone bottom sheet
    more.setAttribute('role', 'menu');
    more.setAttribute('aria-label', 'Chat');
    items.forEach((x, i) => {
      if (x.head) {
        const h = document.createElement('div');
        h.className = 'gx-menu-head';
        h.textContent = x.head;
        more.appendChild(h);
        return;
      }
      const it = document.createElement('button');
      it.type = 'button';
      it.className = 'hx-more-item' + (x.sep ? ' hx-sep' : '') + (x.danger ? ' gx-danger' : '');
      it.setAttribute('role', 'menuitem');
      it.dataset.gx = x.label;
      it.innerHTML = `<span class="hx-more-ic">${x.svg || icon(x.ic, 18)}</span><span>${esc(x.label)}</span>`
        + (x.value ? `<span class="gx-menu-val">${esc(x.value)}</span>` : '');
      it.addEventListener('click', (e) => { e.stopPropagation(); closeMore(); setTimeout(x.go, 0); });
      more.appendChild(it);
    });
    document.body.appendChild(more);
    const r = moreBtn.getBoundingClientRect();
    more.style.top = `${Math.round(r.bottom + 8)}px`;
    more.style.right = `${Math.round(innerWidth - r.right)}px`;
    more.style.left = 'auto';
    more.style.transformOrigin = 'top right';
    moreBtn.setAttribute('aria-expanded', 'true');
  }
  function topBar() {
    const bar = $('.app-titlebar');
    const nb = $('#btnTitlebarNewChat');
    if (!bar || !nb) return;
    if (!moreBtn || !moreBtn.isConnected) {
      moreBtn = document.createElement('button');
      moreBtn.type = 'button';
      moreBtn.id = 'gxChatMore';
      moreBtn.className = 'gx-circ gx-chat-more';
      moreBtn.setAttribute('aria-label', 'Chat options');
      moreBtn.setAttribute('aria-haspopup', 'menu');
      moreBtn.setAttribute('aria-expanded', 'false');
      moreBtn.innerHTML = DOTS(22) + '<span class="gx-dot" hidden></span>';
      moreBtn.addEventListener('click', (e) => { e.stopPropagation(); if (more) closeMore(); else openMore(); });
      nb.after(moreBtn);
    } else if (moreBtn.previousElementSibling !== nb) nb.after(moreBtn);
    const ag = agentsPill();
    const n = ag && shown(ag) ? ag.querySelector('.hx-pill-n') : null;
    const dot = moreBtn.querySelector('.gx-dot');
    if (dot) { dot.hidden = !n; dot.classList.toggle('is-live', !!(n && n.classList.contains('is-live'))); }
  }
  document.addEventListener('pointerdown', (e) => {
    if (more && !more.contains(e.target) && !(moreBtn && moreBtn.contains(e.target))) closeMore();
  }, true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && more) { e.stopPropagation(); closeMore(); if (moreBtn) moreBtn.focus(); } }, true);

  // ── home: two-line greeting ─────────────────────────────────────────────
  function greet() {
    const h = $('#emptyState h2');
    if (!h) return;
    let sub = $('#emptyState .gx-sub');
    if (!sub) { sub = document.createElement('div'); sub.className = 'gx-sub'; sub.textContent = 'What are you up to?'; h.after(sub); }
    else if (sub.previousElementSibling !== h) h.after(sub);
  }

  // ── drawer (phones): floating New + search / settings ────────────────────
  function drawer() {
    const sb = $('aside.sidebar');
    if (!sb) return;
    let f = sb.querySelector(':scope > .gx-drawer-foot');
    if (f && !f.dataset.v2) { f.remove(); f = null; }
    if (!f) {
      f = document.createElement('div');
      f.className = 'gx-drawer-foot';
      f.dataset.v2 = '1';
      f.innerHTML = `<button type="button" class="gx-new" data-gx="new">${icon('Edit02Icon', 20)}<span>New</span></button>
        <div class="gx-pair"><button type="button" class="gx-circ" data-gx="search" aria-label="Search chats">${icon('Search01Icon', 22)}</button>
        <button type="button" class="gx-circ" data-gx="settings" aria-label="Settings">${icon('Settings02Icon', 22)}</button></div>`;
      f.addEventListener('click', (e) => {
        const b = e.target.closest('[data-gx]');
        if (!b) return;
        e.stopPropagation();
        const act = b.dataset.gx;
        if (act === 'new') { const n = $('.hx-side-frame-top [data-act="new"]') || $('#btnNewChat'); if (n) n.click(); return; }
        if (act === 'search') { openSearch(); return; }
        // straight to Settings (the other pages are on More)
        if (act === 'settings') {
          if (window.hxMore && window.hxMore.isOpen()) window.hxMore.close();
          if (window.switchPanel) window.switchPanel('settings', { fromRailClick: true });
          if (typeof window.dismissMobileSidebar === 'function') { try { window.dismissMobileSidebar(); } catch (_) {} }
        }
      });
      sb.appendChild(f);
    }
    // the drawer is glass: the chat behind shows through, blurred most at the left and fading to clear at the
    // right edge (no edge line). One backdrop blur can't vary across an element, so stacked layers each blur
    // a little more and are masked to a narrower band from the left.
    if (!sb.querySelector(':scope > .gx-drawer-glass')) {
      const g = document.createElement('div');
      g.className = 'gx-drawer-glass';
      g.setAttribute('aria-hidden', 'true');
      g.innerHTML = '<i></i><i></i><i></i><i></i><i></i>';
      sb.prepend(g);
    }
  }

  // ── search sheet ────────────────────────────────────────────────────────
  let sheet = null, seq = 0, recents = null;
  const ST = () => window.hxSessionTitles || null;
  const isWorker = (s) => (ST() ? ST().isWorker(s) : /^(COMMAND CENTRE REQUEST\b|You are (the execution worker|taking over from Claude Code|the PLANNER))/.test(String(s.title || '').trim()));
  const titleOf = (s) => (ST() ? ST().title(s) : String(s.title || '')) || 'Untitled chat';
  const ago = (sec) => {
    if (!sec) return '';
    const d = Date.now() / 1000 - sec;
    if (d < 3600) return `${Math.max(1, Math.round(d / 60))} min ago`;
    if (d < 86400) return `${Math.round(d / 3600)} h ago`;
    if (d < 172800) return 'Yesterday';
    return new Date(sec * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  };
  const keep = (s) => s && s.session_id && !s.archived && !isWorker(s) && !(window.hxMotion && window.hxMotion.hides && window.hxMotion.hides(s));
  async function getJSON(u) { const r = await fetch(u, { credentials: 'same-origin' }); if (!r.ok) throw new Error(r.status); return r.json(); }
  function rows(list, q) {
    const box = sheet.querySelector('.gx-s-list');
    const head = sheet.querySelector('.gx-s-head');
    head.textContent = q ? 'Results' : 'Recents';
    if (!list.length) { box.innerHTML = `<p class="gx-s-none">${q ? 'No chats match' : 'No chats yet'}</p>`; return; }
    box.innerHTML = list.slice(0, 40).map((s) => {
      const sub = (s.match_preview || '').replace(/\s+/g, ' ').trim() || ago(s.last_message_at || s.updated_at);
      return `<button type="button" class="gx-s-row" data-sid="${esc(s.session_id)}"><span class="gx-s-ic">${icon('BubbleChatIcon', 22)}</span>
        <span class="gx-s-txt"><b>${esc(titleOf(s))}</b><small>${esc(sub)}</small></span></button>`;
    }).join('');
  }
  async function runSearch(q) {
    const my = ++seq;
    try {
      if (!q) {
        if (!recents) { const d = await getJSON('api/sessions'); recents = (d.sessions || d || []).filter(keep).sort((a, b) => (b.last_message_at || b.updated_at || 0) - (a.last_message_at || a.updated_at || 0)); }
        if (my === seq && sheet) rows(recents, '');
        return;
      }
      const d = await getJSON(`api/sessions/search?q=${encodeURIComponent(q)}&content=1&depth=5`);
      if (my === seq && sheet) rows((d.sessions || []).filter(keep), q);
    } catch (_) { if (my === seq && sheet) sheet.querySelector('.gx-s-list').innerHTML = '<p class="gx-s-none">Couldn\'t search right now</p>'; }
  }
  let tmr = 0;
  function openSearch() {
    if (sheet) return;
    recents = null;
    sheet = document.createElement('div');
    sheet.className = 'gx-search';
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');
    sheet.setAttribute('aria-label', 'Search chats');
    sheet.innerHTML = `<div class="gx-s-scroll"><h2 class="gx-s-head">Recents</h2><div class="gx-s-list"><p class="gx-s-none">Loading…</p></div></div>
      <div class="gx-s-bar"><label class="gx-s-field">${icon('Search01Icon', 20)}<input type="search" placeholder="Search" aria-label="Search chats" autocomplete="off" enterkeyhint="search"></label>
      <button type="button" class="gx-circ gx-s-x" aria-label="Close search">${icon('Cancel01Icon', 22)}</button></div>`;
    document.body.appendChild(sheet);
    root.classList.add('gx-search-open');
    const input = sheet.querySelector('input');
    input.addEventListener('input', () => { clearTimeout(tmr); tmr = setTimeout(() => runSearch(input.value.trim()), 220); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); closeSearch(); } });
    sheet.querySelector('.gx-s-x').addEventListener('click', closeSearch);
    sheet.addEventListener('click', (e) => {
      const r = e.target.closest('.gx-s-row');
      if (!r) return;
      const sid = r.dataset.sid;
      closeSearch();
      if (typeof window.dismissMobileSidebar === 'function') { try { window.dismissMobileSidebar(); } catch (_) {} }
      const go = () => { try { if (typeof loadSession === 'function') loadSession(sid); } catch (_) {} };
      if (panelNow() !== 'chat' && window.switchPanel) Promise.resolve(window.switchPanel('chat', { fromRailClick: true })).then(go, go); else go();
    });
    setTimeout(() => { if (sheet) sheet.classList.add('is-in'); input.focus({ preventScroll: true }); }, 16);
    runSearch('');
  }
  function closeSearch() {
    if (!sheet) return;
    const s = sheet; sheet = null; seq++;
    root.classList.remove('gx-search-open');
    s.classList.remove('is-in');
    setTimeout(() => s.remove(), 220);
  }
  window.gxSearch = { open: openSearch, close: closeSearch };
  // the drawer's own search icon (sidebar.js) opens the sheet on phones
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('.hx-side-frame-top [data-act="search"]');
    if (!b || !phone()) return;
    e.preventDefault(); e.stopImmediatePropagation();
    openSearch();
  }, true);

  // ── settings index (phones) ─────────────────────────────────────────────
  const GROUPS = [['conversation', 'appearance', 'preferences'], ['providers', 'plugins', 'extensions'],
    ['page:skills', 'page:memory', 'page:workspaces', 'page:profiles', 'page:insights', 'page:logs'], ['system', 'help']];
  let setIndex = true, lastPanel = '';
  function settings() {
    const host = $('#mainSettings');
    const mainEl = $('main.main');
    const p = mainEl && mainEl.classList.contains('showing-settings') ? 'settings' : panelNow();
    if (p !== lastPanel) { if (p === 'settings') setIndex = true; lastPanel = p; }
    const on = p === 'settings' && phone();
    root.classList.toggle('gx-set-index', on && setIndex);
    root.classList.toggle('gx-set-pane', on && !setIndex);
    if (!host || !on) return;
    let idx = host.querySelector(':scope > .gx-set-idx');
    const items = [...document.querySelectorAll('.side-menu-item[data-settings-section]')]
      .filter((b) => b.style.display !== 'none' && !b.hidden);
    const sig = items.map((b) => b.dataset.settingsSection + ':' + b.textContent.trim()).join('|');
    if (!idx) {
      idx = document.createElement('div');
      idx.className = 'gx-set-idx';
      idx.addEventListener('click', (e) => {
        const r = e.target.closest('[data-sec]');
        if (!r) return;
        if (r.dataset.sec.startsWith('page:')) { openToolPage(r.dataset.sec.slice(5)); return; }
        setIndex = false;
        if (typeof window.switchSettingsSection === 'function') window.switchSettingsSection(r.dataset.sec, { fromSidebarItem: true });
        settings();
        const m = host.querySelector('.settings-main'); if (m) m.scrollTop = 0;
      });
      host.prepend(idx);
    }
    if (idx.__sig !== sig) {
      idx.__sig = sig;
      const by = new Map(items.map((b) => [b.dataset.settingsSection, b]));
      const row = (b) => {
        const svg = b.querySelector('svg');
        return `<button type="button" class="gx-set-row" data-sec="${esc(b.dataset.settingsSection)}"><span class="gx-set-ic">${svg ? svg.outerHTML : ''}</span>
          <span class="gx-set-lb">${esc(b.textContent.trim())}</span><span class="gx-set-chev">${icon('ArrowRight01Icon', 16)}</span></button>`;
      };
      const used = new Set();
      const groups = GROUPS.map((g) => g.filter((k) => by.has(k)).map((k) => { used.add(k); return row(by.get(k)); }).join('')).filter(Boolean);
      const rest = items.filter((b) => !used.has(b.dataset.settingsSection)).map(row).join('');
      if (rest) groups.push(rest);
      idx.innerHTML = `<h1 class="gx-set-title">Settings</h1>` + groups.map((g) => `<div class="gx-set-group">${g}</div>`).join('');
    }
    // inside a section: a round back button to the index, in the title bar beside the menu button (where Back
    // to chats sits on the index). It lives in the title bar itself: inside the page the bar covered it and
    // swallowed the tap.
    let back = $('.gx-set-back');
    if (!back) {
      back = document.createElement('button');
      back.type = 'button';
      back.className = 'gx-set-back gx-circ';
      back.setAttribute('aria-label', 'All settings');
      back.innerHTML = icon('ArrowLeft01Icon', 22);
      back.addEventListener('click', () => { setIndex = true; settings(); const h = $('#mainSettings'), m = h && h.querySelector('.settings-main'); if (m) m.scrollTop = 0; if (h) h.scrollTop = 0; });
    }
    const tb = $('.app-titlebar');
    if (tb && back.parentNode !== tb) tb.prepend(back);
  }

  // ── keep it all in place (upstream re-renders freely) ───────────────────
  // the search field rides above the on-screen keyboard
  const vv = window.visualViewport;
  if (vv) {
    const kb = () => root.style.setProperty('--gx-kb', `${Math.max(0, Math.round(innerHeight - vv.height - vv.offsetTop))}px`);
    vv.addEventListener('resize', kb); vv.addEventListener('scroll', kb);
  }

  // ── iOS home-screen app: a page shorter than the screen ─────────────────
  // iOS can size the installed app's page one status-bar height short of the screen and draws nothing below it.
  // When the page is that much shorter than the screen with no keyboard up, html.gx-vgap tells the CSS the page's
  // bottom isn't the screen's bottom (no home-indicator padding under the composer). Nothing is moved below it.
  // localStorage gx-vgap-test=1 lets the acceptance test try it outside an iPhone.
  function vgap() {
    let test = false; try { test = localStorage.getItem('gx-vgap-test') === '1'; } catch (_) {}
    const ios = /iP(hone|od|ad)/.test(navigator.userAgent) && (navigator.standalone === true || matchMedia('(display-mode: standalone)').matches);
    let gap = 0;
    if ((ios || test) && phone()) {
      const portrait = innerHeight >= innerWidth;
      const full = portrait ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height);
      const d = Math.round(full - innerHeight);
      if (d >= 12 && d <= 90) gap = d;  // a keyboard or a real browser bar is far bigger: leave those alone
    }
    if (root.style.getPropertyValue('--gx-vgap') !== gap + 'px') root.style.setProperty('--gx-vgap', gap + 'px');
    root.classList.toggle('gx-vgap', gap > 0);
  }

  // ── Settings › a tool page (Skills, Memory, Insights…) on a phone: the page itself, never the drawer over it,
  // and its Back returns to the Settings index (not the chat)
  let fromSettings = false;
  function dropDrawer() {
    if (!phone() || !$('.sidebar.mobile-open') || typeof window.dismissMobileSidebar !== 'function') return;
    try { window.dismissMobileSidebar(); } catch (_) {}
  }
  function openToolPage(p) {
    if (!window.switchPanel) return;
    // not as a rail click: on a phone that opens the drawer over the page (sidebar.js moves the list into the page anyway)
    Promise.resolve(window.switchPanel(p)).then(dropDrawer, dropDrawer);
    dropDrawer(); setTimeout(dropDrawer, 0); setTimeout(dropDrawer, 250);
    fromSettings = phone();
  }
  window.gxOpenToolPage = openToolPage;
  addEventListener('click', (e) => {
    if (!fromSettings || !e.target.closest) return;
    if (e.target.closest('.hx-panel-back')) {
      // an item open inside a list page (Memory › a note): sidebar.js takes its Back to the list first
      if (phone() && document.querySelector('main.main > .hx-il.hx-il-detail:not(.hx-il-stack)')) return;
      e.preventDefault(); e.stopImmediatePropagation();
      fromSettings = false;
      if (window.switchPanel) Promise.resolve(window.switchPanel('settings')).then(dropDrawer, dropDrawer);
      return;
    }
    if (e.target.closest('.sidebar, #btnHamburger, #btnNewChat, #btnTitlebarNewChat, .gx-search')) fromSettings = false;
  }, true);

  function tick() {
    vgap();
    root.classList.toggle('gx-chat', panelNow() === 'chat');
    syncEmpty();
    greet();
    if (phone()) drawer();
    topBar();
    settings();
  }
  tick();
  setInterval(tick, 500);
  // Opening Settings must land on the index at once: upstream shows its default section (Appearance) the
  // moment <main> gets showing-settings, so react to that class change before the next paint, not on the tick.
  const mainEl = $('main.main');
  if (mainEl) new MutationObserver(() => settings()).observe(mainEl, { attributes: true, attributeFilter: ['class'] });
  // the keyboard opening or closing resizes the page on phones: keep the menu; only a switch between the
  // phone and desktop layouts (sheet vs popover) closes it
  let wasPhone = phone();
  addEventListener('resize', () => { tick(); if (phone() !== wasPhone) { wasPhone = phone(); if (menu) closeMenu(); } });
})();
