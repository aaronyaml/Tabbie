/* Tabbie: hold a chat in the phone drawer to act on it (plain JS, no build step). Pairs with hold-menu.css.
 * Phones only (≤640px). The rows have no ⋯ button: a long press (upstream's own gesture, sessions.js) opens
 * upstream's action menu, and this turns it into a "peek": everything behind is blurred, a card previews the
 * chat's last messages (tap it to open the chat), and the menu sits under it with the chat's day at the top
 * (Today / Yesterday / a date), then Pin, Rename, Add to project, Archive, Duplicate and Delete (no share, copy
 * link, export or new title: tabbie-ui.js drops those from every chat menu). The menu and its actions stay upstream's: this only moves and relabels them.
 * A light tap of haptic feedback on open where the phone allows it.
 */
(() => {
  'use strict';
  if (window.__gxHold) return;
  window.__gxHold = true;

  const phone = () => innerWidth <= 640;
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const tr = (k, fb) => { try { const v = typeof t === 'function' ? t(k) : ''; return v && v !== k ? v : fb; } catch (_) { return fb; } };

  // ── haptics: Android has vibrate; iOS Safari (17.4+) ticks when a switch checkbox is toggled via its label ──
  let sw = null;
  function haptic() {
    try { if (navigator.vibrate && navigator.vibrate(12)) return; } catch (_) {}
    try {
      if (!sw) {
        sw = document.createElement('label');
        sw.className = 'gx-haptic';
        sw.setAttribute('aria-hidden', 'true');
        sw.innerHTML = '<input type="checkbox" switch tabindex="-1">';
        // its click must not reach the page: upstream closes the menu on any click outside it
        sw.addEventListener('click', (e) => e.stopPropagation());
        document.body.appendChild(sw);
      }
      sw.click();
    } catch (_) {}
  }

  function sessionOf(sid) {
    try {
      const all = typeof _allSessions !== 'undefined' && Array.isArray(_allSessions) ? _allSessions : [];
      return all.find((s) => s && s.session_id === sid) || null;
    } catch (_) { return null; }
  }
  function dayLabel(s) {
    let ts = s && (s.last_message_at || s.updated_at || s.created_at);
    if (!ts) return '';
    if (ts < 1e12) ts *= 1000;
    const d = new Date(ts), now = new Date();
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(now) - day(d)) / 86400000);
    if (diff <= 0) return 'Today';
    if (diff === 1) return 'Yesterday';
    if (diff < 7) return d.toLocaleDateString(undefined, { weekday: 'long' });
    return d.toLocaleDateString(undefined, { day: 'numeric', month: 'long', ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) });
  }
  const textOf = (m) => {
    const c = m && m.content;
    if (typeof c === 'string') return c;
    if (Array.isArray(c)) return c.map((p) => (typeof p === 'string' ? p : p && p.type === 'text' ? p.text || '' : '')).join(' ');
    return '';
  };
  const clip = (s, n) => { s = s.replace(/```[\s\S]*?(```|$)/g, ' [code] ').replace(/[#*_`>|]+/g, '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n).replace(/\s+\S*$/, '') + '…' : s; };

  // ── the menu's rows: short labels, primary ones first, the rest behind More, Delete last ──
  const KEYS = {
    pin: ['session_pin', 'Pin conversation', 'Pin'], unpin: ['session_unpin', 'Unpin conversation', 'Unpin'],
    rename: ['session_rename', 'Rename conversation', 'Rename'], move: ['session_move_project', 'Move to project', ''],
    archive: ['session_archive', 'Archive conversation', 'Archive'], restore: ['session_restore', 'Restore conversation', 'Restore'],
    hide: ['session_hide_external', 'Hide from list', 'Hide from list'], stop: ['session_stop_response', 'Stop response', 'Stop response'],
    del: ['session_delete', 'Delete conversation', 'Delete'], dup: ['session_duplicate', 'Duplicate conversation', 'Duplicate'],
  };
  const PRIMARY = ['stop', 'pin', 'unpin', 'rename', 'move', 'archive', 'restore', 'hide'];
  const MORE_SVG = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><circle cx="5" cy="12" r="1.3" fill="currentColor"/><circle cx="12" cy="12" r="1.3" fill="currentColor"/><circle cx="19" cy="12" r="1.3" fill="currentColor"/></svg>';
  const PIN_SVG = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.6 3.6 20.4 9.4a1 1 0 0 1-.3 1.6l-3.4 1.5-3.2 3.2.3 3.4a1 1 0 0 1-1.7.8L4.1 11.9a1 1 0 0 1 .8-1.7l3.4.3 3.2-3.2 1.5-3.4a1 1 0 0 1 1.6-.3Z"/><path d="m4 20 4.5-4.5"/></svg>';
  function arrange(menu, s) {
    const opts = [...menu.querySelectorAll(':scope > .session-action-opt')];
    const keyOf = (o) => {
      const name = ((o.querySelector('.ws-opt-name') || o).textContent || '').trim();
      return Object.keys(KEYS).find((k) => name === tr(KEYS[k][0], KEYS[k][1])) || '';
    };
    const head = document.createElement('div');
    head.className = 'gx-hold-day';
    head.textContent = dayLabel(s) || 'Chat';
    const prim = [], rest = [];
    let del = null;
    opts.forEach((o) => {
      if (window.gxDropAction && window.gxDropAction(o)) { o.remove(); return; }
      const k = keyOf(o);
      o.dataset.gxKey = k || 'other';
      const nm = o.querySelector('.ws-opt-name');
      if (k === 'move' && nm) nm.textContent = s && s.project_id ? 'Move to project' : 'Add to project';
      else if (k && KEYS[k][2] && nm) nm.textContent = KEYS[k][2];
      if ((k === 'pin' || k === 'unpin') && o.querySelector('.ws-opt-icon')) o.querySelector('.ws-opt-icon').innerHTML = PIN_SVG;
      if (k === 'move') o.insertAdjacentHTML('beforeend', '<span class="gx-hold-chev" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></svg></span>');
      if (k === 'del') { del = o; o.classList.add('gx-hold-danger'); }
      else if (PRIMARY.includes(k)) prim.push(o);
      else rest.push(o);
    });
    prim.sort((a, b) => PRIMARY.indexOf(a.dataset.gxKey) - PRIMARY.indexOf(b.dataset.gxKey));
    menu.prepend(head);
    let at = head;
    prim.forEach((o) => { at.after(o); at = o; });
    // one or two leftovers (Duplicate) sit in the list itself; a More fold only when there'd be more
    if (rest.length && rest.length <= 2) { rest.forEach((o) => { at.after(o); at = o; }); rest.length = 0; }
    if (rest.length) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'ws-opt session-action-opt gx-hold-more';
      more.setAttribute('role', 'menuitem');
      more.setAttribute('aria-expanded', 'false');
      more.innerHTML = `<span class="ws-opt-action"><span class="ws-opt-icon">${MORE_SVG}</span><span class="session-action-copy"><span class="ws-opt-name">More</span></span></span>`;
      more.addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        const on = !menu.classList.contains('gx-hold-expanded');
        menu.classList.toggle('gx-hold-expanded', on);
        more.setAttribute('aria-expanded', String(on));
        if (cur) cur.card.classList.toggle('is-tucked', on);
        layout();
      });
      at.after(more); at = more;
      rest.forEach((o) => { o.classList.add('gx-hold-extra'); at.after(o); at = o; });
    }
    if (del) menu.append(del);
  }

  // ── the peek: blur, preview card, menu under it ──
  let cur = null;  // {menu, row, bg, card, sid}
  function open(menu, row) {
    const sid = row.dataset.sid;
    const s = sessionOf(sid);
    haptic();
    try { const sel = getSelection(); if (sel) sel.removeAllRanges(); } catch (_) {}
    if (document.activeElement && document.activeElement !== document.body) { try { document.activeElement.blur(); } catch (_) {} }
    const bg = document.createElement('div');
    bg.className = 'gx-hold-bg';
    // the finger is still down from the long press: the backdrop only takes taps once it's lifted
    bg.style.pointerEvents = 'none';
    const arm = () => { bg.style.pointerEvents = ''; };
    addEventListener('touchend', arm, { once: true, capture: true });
    addEventListener('pointerup', arm, { once: true, capture: true });
    setTimeout(arm, 900);
    bg.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); shut(); });
    const card = document.createElement('button');
    card.type = 'button';
    card.tabIndex = -1;
    card.className = 'gx-hold-card';
    card.setAttribute('aria-label', 'Open chat');
    const title = (row.querySelector('.session-title') || {}).textContent || (s && s.title) || 'Chat';
    card.innerHTML = `<b class="gx-hold-title">${esc(title.trim())}</b><div class="gx-hold-msgs"><p class="gx-hold-wait">Loading…</p></div>`;
    card.addEventListener('click', (e) => {
      e.preventDefault(); e.stopPropagation();
      shut();
      try { if (typeof loadSession === 'function') loadSession(sid); } catch (_) {}
      try { if (typeof window.dismissMobileSidebar === 'function') window.dismissMobileSidebar(); } catch (_) {}
    });
    document.body.append(bg, card);
    menu.classList.add('gx-hold');  // stays where upstream put it (moving it would read as closing); CSS lifts it over the blur
    arrange(menu, s);
    row.classList.add('gx-held');
    document.documentElement.classList.add('gx-holding');
    cur = { menu, row, bg, card, sid };
    layout();
    requestAnimationFrame(() => { bg.classList.add('is-in'); card.classList.add('is-in'); menu.classList.add('gx-hold-in'); });
    preview(sid, card);
  }
  function preview(sid, card) {
    fetch(`api/session?session_id=${encodeURIComponent(sid)}&messages=1&resolve_model=0&msg_limit=6`, { credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!cur || cur.sid !== sid) return;
        const ms = ((d && (d.session || d).messages) || []).filter((m) => (m.role === 'user' || m.role === 'assistant') && textOf(m).trim()).slice(-4);
        const box = card.querySelector('.gx-hold-msgs');
        box.innerHTML = ms.length ? ms.map((m) => `<p class="gx-hold-m is-${m.role}">${esc(clip(textOf(m), m.role === 'user' ? 140 : 320))}</p>`).join('')
          : '<p class="gx-hold-wait">No messages yet</p>';
        layout();
      })
      .catch(() => { if (cur && cur.sid === sid) { const b = card.querySelector('.gx-hold-msgs'); if (b) b.innerHTML = ''; layout(); } });
  }
  // card on top, menu right under it, the pair centred on screen; the card gives way when space is short
  function layout() {
    if (!cur) return;
    const { menu, card } = cur;
    const { t: safeT, b: safeB } = safe();
    const top0 = safeT + 16, bot0 = innerHeight - safeB - 16, gap = 14;
    menu.style.left = ''; menu.style.top = ''; menu.style.maxHeight = '';
    const mh = Math.min(menu.scrollHeight, bot0 - top0);
    const tucked = card.classList.contains('is-tucked');
    const room = bot0 - top0 - mh - gap;
    card.style.maxHeight = '';
    const want = tucked ? 0 : Math.min(card.scrollHeight, Math.max(0, room), innerHeight * 0.5);
    card.style.maxHeight = `${Math.round(want)}px`;
    card.classList.toggle('is-gone', want < 90);
    const total = (want >= 90 ? want + gap : 0) + mh;
    const start = Math.max(top0, top0 + (bot0 - top0 - total) / 2);
    card.style.top = `${Math.round(start)}px`;
    menu.style.setProperty('top', `${Math.round(want >= 90 ? start + want + gap : start)}px`, 'important');
    menu.style.setProperty('max-height', `${Math.round(mh)}px`, 'important');
  }
  let probe = null;
  function safe() {
    if (!probe) {
      probe = document.createElement('div');
      probe.style.cssText = 'position:fixed;left:0;top:0;width:0;height:0;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)';
      document.body.appendChild(probe);
    }
    const c = getComputedStyle(probe);
    return { t: parseFloat(c.paddingTop) || 0, b: parseFloat(c.paddingBottom) || 0 };
  }
  function shut() { try { if (typeof closeSessionActionMenu === 'function') closeSessionActionMenu(); } catch (_) {} cleanup(); }
  function cleanup() {
    if (!cur) return;
    const { bg, card, row } = cur;
    cur = null;
    row.classList.remove('gx-held');
    document.documentElement.classList.remove('gx-holding');
    bg.classList.remove('is-in'); card.classList.remove('is-in');
    setTimeout(() => { bg.remove(); card.remove(); }, 220);
  }

  // upstream appends .session-action-menu to <body>; take it over when it came from a held chat row
  new MutationObserver((recs) => {
    for (const r of recs) {
      for (const n of r.addedNodes) {
        if (n.nodeType !== 1 || !n.classList.contains('session-action-menu') || n.classList.contains('gx-hold') || !phone()) continue;
        let anchor = null;
        try { anchor = typeof _sessionActionAnchor !== 'undefined' ? _sessionActionAnchor : null; } catch (_) {}
        const row = anchor && anchor.closest && anchor.closest('#sessionList .session-item[data-sid]');
        if (row) open(n, row);
      }
      for (const n of r.removedNodes) if (cur && n === cur.menu) cleanup();
    }
  }).observe(document.body, { childList: true });
  addEventListener('resize', () => { if (cur) { if (!phone()) shut(); else layout(); } });
  // while held, nothing gets selected (iOS keeps the touch alive and would start a text selection in the card)
  document.addEventListener('selectionchange', () => {
    if (!cur) return;
    try { const sel = getSelection(); if (sel && !sel.isCollapsed) sel.removeAllRanges(); } catch (_) {}
  });
  document.addEventListener('selectstart', (e) => { if (cur) e.preventDefault(); }, true);
  document.addEventListener('contextmenu', (e) => { if (cur) e.preventDefault(); }, true);
  window.gxHold = { isOpen: () => !!cur, close: shut };
})();
