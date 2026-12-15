/* Tabbie: small app-wide pieces of the new look (plain JS, no build step). Pairs with tabbie-ui.css.
 *  - Chat menus: Copy link, Share, Export as HTML and Regenerate title are gone from every chat's menu
 *    (sidebar ⋯, phone hold menu). gxDropAction(opt) says whether a menu row is one of those.
 *  - Rename: a small glass dialog (window.gxRename(session)), used by the phone chat ⋯ menu.
 *  - Settings: Skills, Memory, Spaces, Agent profiles, Insights and Logs are rows in Settings (they open their page).
 *  - Kanban is removed: its rail buttons are hidden and its page or /kanban falls back to the chat.
 *  - The mic has no "Dictate" hover label (it keeps its accessible name).
 *  - The send button: while a reply is still coming and nothing is typed it is a stop button (a slightly
 *    rounded filled square), drawn here over upstream's outlined one.
 */
(() => {
  'use strict';
  if (window.__hxTabbieUi) return;
  window.__hxTabbieUi = true;

  const $ = (s, r) => (r || document).querySelector(s);
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const tr = (k, fb) => { try { const v = typeof t === 'function' ? t(k) : ''; return v && v !== k ? v : fb; } catch (_) { return fb; } };

  // ── chat menus: drop what Tabbie doesn't need ─────────────────────────────────────────────────────
  const DROP_KEYS = [['session_copy_link', 'Copy link'], ['session_share', 'Share'], ['session_export_html', 'Export as HTML'],
    ['session_title_regenerate', 'Regenerate title'], ['session_unshare', 'Stop sharing'],
    ['session_archive', 'Archive conversation'], ['session_restore', 'Restore conversation']]; // Tabbie has no archive: a chat is kept or deleted
  const DROP_RE = /^(copy (share )?link|share( conversation| link| publicly)?|stop sharing|export( as)? (html|markdown|json)|export|regenerate title|new title|(un)?archive|restore)$/i;
  function gxDropAction(opt) {
    const name = ((opt.querySelector('.ws-opt-name') || opt).textContent || '').trim();
    if (!name) return false;
    if (DROP_RE.test(name)) return true;
    return DROP_KEYS.some(([k, fb]) => name === tr(k, fb));
  }
  window.gxDropAction = gxDropAction;
  function trimMenu(menu) {
    menu.querySelectorAll(':scope > .session-action-opt, :scope > button, :scope > [role="menuitem"]').forEach((o) => { if (gxDropAction(o)) o.remove(); });
    menu.classList.add('gx-chat-actions');
  }
  new MutationObserver((recs) => {
    for (const r of recs) for (const n of r.addedNodes) {
      if (n.nodeType === 1 && n.classList.contains('session-action-menu')) trimMenu(n);
    }
  }).observe(document.body, { childList: true });

  // ── rename dialog ─────────────────────────────────────────────────────────────────────────────────
  function gxRename(session) {
    if (!session || !session.session_id) return;
    const old = (window.hxSessionTitles ? window.hxSessionTitles.title(session) : session.title) || '';
    const wrap = document.createElement('div');
    wrap.className = 'gx-dialog';
    wrap.innerHTML = `<div class="gx-dialog-scrim"></div><form class="gx-dialog-card" role="dialog" aria-modal="true" aria-label="Rename chat">
      <h2>Rename chat</h2><input type="text" class="gx-dialog-input" value="${esc(old)}" aria-label="Chat name" autocomplete="off" enterkeyhint="done" maxlength="200">
      <div class="gx-dialog-btns"><button type="button" class="gx-dialog-btn" data-x>Cancel</button><button type="submit" class="gx-dialog-btn is-primary">Save</button></div></form>`;
    document.body.appendChild(wrap);
    const input = wrap.querySelector('input');
    const close = () => { wrap.classList.remove('is-in'); setTimeout(() => wrap.remove(), 200); };
    wrap.querySelector('.gx-dialog-scrim').addEventListener('click', close);
    wrap.querySelector('[data-x]').addEventListener('click', close);
    wrap.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    wrap.querySelector('form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = input.value.trim() || 'Untitled';
      close();
      if (name === old) return;
      try {
        await api('/api/session/rename', { method: 'POST', body: JSON.stringify({ session_id: session.session_id, title: name }) });
        session.title = name;
        try { const c = (_allSessions || []).find((x) => x && x.session_id === session.session_id); if (c) c.title = name; } catch (_) {}
        try { if (S.session && S.session.session_id === session.session_id) { S.session.title = name; if (typeof syncTopbar === 'function') syncTopbar(); } } catch (_) {}
        if (typeof renderSessionList === 'function') renderSessionList();
      } catch (err) { try { showToast('Couldn\'t rename: ' + (err && err.message || err)); } catch (_) {} }
    });
    requestAnimationFrame(() => { wrap.classList.add('is-in'); input.focus(); input.select(); });
  }
  window.gxRename = gxRename;

  // ── Settings: the tool pages as rows (phone index reads these too: data-settings-section="page:…") ──
  const PAGES = [['skills', 'Skills', 'Layers01Icon'], ['memory', 'Memory', 'Brain01Icon'], ['workspaces', 'Spaces', 'Folder01Icon'],
    ['profiles', 'Agent profiles', 'UserCircleIcon'], ['insights', 'Insights', 'Analytics01Icon'], ['logs', 'Logs', 'FileTextIcon']];
  function settingsPages() {
    const help = $('.side-menu-item[data-settings-section="help"]');
    const menu = help && help.parentNode;
    if (!menu || menu.querySelector('.hx-set-page')) return;
    const frag = document.createDocumentFragment();
    const head = document.createElement('div');
    head.className = 'hx-set-page-h';
    head.textContent = 'Tools';
    frag.appendChild(head);
    PAGES.forEach(([p, label, ic]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'side-menu-item hx-set-page';
      b.dataset.settingsSection = 'page:' + p;
      b.innerHTML = `${icon(ic, 16)}<span>${esc(label)}</span>`;
      b.addEventListener('click', (e) => { e.stopImmediatePropagation(); e.preventDefault(); if (window.gxOpenToolPage) window.gxOpenToolPage(p); else if (window.switchPanel) window.switchPanel(p, { fromRailClick: true }); }, true);
      frag.appendChild(b);
    });
    const sys = $('.side-menu-item[data-settings-section="system"]');
    menu.insertBefore(frag, sys || help);
  }

  // ── Kanban: gone ──────────────────────────────────────────────────────────────────────────────────
  function noKanban() {
    document.querySelectorAll('[data-panel="kanban"]').forEach((b) => { if (!b.hidden) { b.hidden = true; b.classList.add('nav-tab-hidden'); b.style.display = 'none'; } });
    let p = '';
    try { p = typeof _currentPanel !== 'undefined' ? _currentPanel : ''; } catch (_) {}
    if (p === 'kanban' && window.switchPanel) window.switchPanel('chat');
    const sp = window.switchPanel;
    if (typeof sp === 'function' && !sp.hxNoKanban) {
      const wrapped = function (name, ...rest) { return sp.call(this, name === 'kanban' ? 'chat' : name, ...rest); };
      wrapped.hxNoKanban = true;
      Object.keys(sp).forEach((k) => { try { wrapped[k] = sp[k]; } catch (_) {} });
      window.switchPanel = wrapped;
    }
  }

  // ── mic: no hover label ───────────────────────────────────────────────────────────────────────────
  function mic() {
    const m = $('#btnMic');
    if (!m || m.dataset.hxNoTip) return;
    m.dataset.hxNoTip = '1';
    m.classList.remove('has-tooltip');
    m.removeAttribute('data-tooltip');
    m.removeAttribute('data-i18n-title');
    m.removeAttribute('title');
    if (!m.getAttribute('aria-label')) m.setAttribute('aria-label', 'Dictate');
    // upstream sets a title again when dictation starts/stops: keep it off
    new MutationObserver(() => { if (m.hasAttribute('title')) m.removeAttribute('title'); if (m.hasAttribute('data-tooltip')) m.removeAttribute('data-tooltip'); })
      .observe(m, { attributes: true, attributeFilter: ['title', 'data-tooltip'] });
  }

  // ── send / stop ───────────────────────────────────────────────────────────────────────────────────
  function stopBtn() {
    const b = $('#btnSend');
    if (!b) return;
    // upstream draws its own outlined square for Stop; the CSS fills and rounds it (no icon swap to fight over)
    // after a reload the reply reattaches a moment later: if it's running and nothing is typed, make sure the
    // button has caught up (it must be the stop square, never the send arrow)
    try {
      const m = $('#msg');
      if (S.busy && S.activeStreamId && m && !m.value.trim() && !b.classList.contains('stop') && typeof updateSendBtn === 'function'
        && typeof getComposerPrimaryAction === 'function' && getComposerPrimaryAction() === 'stop') updateSendBtn();
    } catch (_) {}
    const stop = b.classList.contains('stop') || b.dataset.action === 'stop';
    if (document.documentElement.classList.contains('hx-replying') !== stop) document.documentElement.classList.toggle('hx-replying', stop);
  }
  function watchSend() {
    const b = $('#btnSend');
    if (!b || b.__hxStop) return;
    b.__hxStop = true;
    new MutationObserver(stopBtn).observe(b, { attributes: true, attributeFilter: ['class', 'data-action'] });
    setInterval(stopBtn, 1000);
    stopBtn();
  }

  // ── context window popover: a brand bar for how full it is ──────────────────────────────────────
  function ctxBar() {
    const tip = $('#ctxTooltip'), pct = $('#ctxPercent');
    if (!tip || !pct) return;
    let bar = tip.querySelector('.hx-ctx-bar');
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'hx-ctx-bar';
      bar.innerHTML = '<i></i>';
      const title = tip.querySelector('.ctx-tooltip-title');
      if (title) title.after(bar); else tip.prepend(bar);
      new MutationObserver(ctxBar).observe(pct, { childList: true, characterData: true, subtree: true });
    }
    const n = Math.max(0, Math.min(100, parseFloat(pct.textContent) || 0));
    bar.style.setProperty('--p', n + '%');
  }

  // ── confirm dialog: the question is the title ("Delete this chat?"), not "Confirm action" ─────────
  function confirmLook() {
    const sc = window.showConfirmDialog;
    if (typeof sc !== 'function' || sc.hxLook) return;
    const generic = () => tr('dialog_confirm_title', 'Confirm action');
    const wrapped = function (opts = {}) {
      const o = Object.assign({}, opts);
      const msg = String(o.message || '').trim();
      if ((!o.title || o.title === generic()) && msg && msg.length <= 90 && !msg.includes('\n')) {
        o.title = msg.replace(/\bconversation(s?)\b/g, 'chat$1');
        o.message = o.danger ? 'This can\'t be undone.' : '';
      }
      return sc.call(this, o);
    };
    wrapped.hxLook = true;
    window.showConfirmDialog = wrapped;
  }

  // ── reply to a message: swipe it left (touch) or its Reply button (desktop) ──────────────────────────
  // The reply shows as a chip above the composer. On send the message starts with one marker line
  //   ↩ Replying to Tabbie's earlier message: "…"
  // so the whole history still goes to the model and it knows which message this answers; in the chat
  // that line is drawn as a quote (tap it to jump to the message).
  const RE_REPLY = /^↩ Replying to (.+?) earlier message: "([\s\S]*?)"\n\n/;
  let reply = null;  // { sid, who, text, anchor }
  const botName = () => { try { return (window.hxBrand && window.hxBrand.name) || (typeof assistantDisplayName === 'function' && assistantDisplayName()) || 'Tabbie'; } catch (_) { return 'Tabbie'; } };
  const excerptOf = (t) => { const x = String(t || '').replace(/\s+/g, ' ').trim(); return x.length > 220 ? x.slice(0, 219).trimEnd() + '…' : x; };
  function targetOf(el) {
    if (!el || !el.closest) return null;
    const seg = el.closest('.assistant-segment[data-raw-text]');
    const row = el.closest('#msgInner .msg-row');
    if (!row) return null;
    const role = row.dataset.role;
    if (role !== 'user' && role !== 'assistant') return null;
    const src = seg || (role === 'user' ? row : [...row.querySelectorAll('.assistant-segment[data-raw-text]')].pop());
    let raw = src && src.getAttribute('data-raw-text');
    if (!raw) return null;
    raw = raw.replace(RE_REPLY, '');
    if (!raw.trim()) return null;
    return { row, role, raw, anchor: (src.getAttribute('data-message-anchor-key') || '') };
  }
  function chip() {
    let c = document.getElementById('tbReply');
    const box = document.getElementById('composerBox');
    if (!reply || !box) { if (c) c.remove(); document.documentElement.classList.remove('tb-replying'); return; }
    if (!c) {
      c = document.createElement('div');
      c.id = 'tbReply';
      c.innerHTML = `<span class="tb-reply-ic">${icon('ArrowTurnBackwardIcon', 16)}</span><span class="tb-reply-tx"><b></b><span></span></span>`
        + `<button type="button" class="tb-reply-x" aria-label="Cancel reply">${icon('Cancel01Icon', 16)}</button>`;
      c.querySelector('.tb-reply-x').addEventListener('click', (e) => { e.preventDefault(); reply = null; chip(); });
      c.querySelector('.tb-reply-tx').addEventListener('click', () => jumpTo(reply && reply.text));
    }
    if (c.nextElementSibling !== box) box.before(c);
    c.querySelector('b').textContent = reply.who === 'my' ? 'Replying to your message' : `Replying to ${reply.who}`;
    c.querySelector('.tb-reply-tx > span').textContent = reply.text;
    document.documentElement.classList.add('tb-replying');
  }
  function setReply(t) {
    let sidNow = ''; try { sidNow = S.session && S.session.session_id; } catch (_) {}
    reply = { sid: sidNow, who: t.role === 'user' ? 'my' : botName(), text: excerptOf(t.raw), anchor: t.anchor };
    chip();
    const m = document.getElementById('msg');
    if (m) { try { m.focus({ preventScroll: true }); } catch (_) { m.focus(); } }
    try { if (navigator.vibrate) navigator.vibrate(8); } catch (_) {}
  }
  window.tbReply = { set: (el) => { const t = targetOf(el); if (t) setReply(t); return !!t; }, get: () => reply, clear: () => { reply = null; chip(); } };
  function hookSend() {
    const sd = window.send;
    if (typeof sd !== 'function' || sd.tbReply) return;
    const w = function () {
      const m = document.getElementById('msg');
      let sidNow = ''; try { sidNow = S.session && S.session.session_id; } catch (_) {}
      if (reply && m && reply.sid === sidNow && m.value.trim() && !m.value.trim().startsWith('/') && !RE_REPLY.test(m.value)) {
        const who = reply.who === 'my' ? 'my' : `${reply.who}'s`;
        m.value = `↩ Replying to ${who} earlier message: "${reply.text.replace(/"/g, '”')}"\n\n` + m.value;
        reply = null; chip();
      }
      return sd.apply(this, arguments);
    };
    w.tbReply = true;
    Object.keys(sd).forEach((k) => { try { w[k] = sd[k]; } catch (_) {} });
    window.send = w;
  }
  // a reply belongs to its chat: switching chats drops it
  function replyChat() {
    if (!reply) return;
    let sidNow = ''; try { sidNow = S.session && S.session.session_id; } catch (_) {}
    if (sidNow !== reply.sid) { reply = null; chip(); } else chip();
  }
  function jumpTo(text) {
    if (!text) return;
    const key = text.replace(/…$/, '').slice(0, 60);
    const rows = [...document.querySelectorAll('#msgInner [data-raw-text]')];
    const hit = rows.find((r) => excerptOf((r.getAttribute('data-raw-text') || '').replace(RE_REPLY, '')).startsWith(key));
    const row = hit && (hit.closest('.msg-row') || hit);
    if (!row) return;
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    row.classList.remove('tb-flash'); void row.offsetWidth; row.classList.add('tb-flash');
    setTimeout(() => row.classList.remove('tb-flash'), 1400);
  }
  // the marker line, drawn as a quote in the sent message
  function quotes() {
    document.querySelectorAll('#msgInner .msg-row[data-role="user"] > .msg-body:not([data-tb-q])').forEach((b) => {
      const raw = b.closest('.msg-row').getAttribute('data-raw-text') || b.textContent || '';
      const m = RE_REPLY.exec(raw);
      b.dataset.tbQ = m ? '1' : '0';
      if (!m) return;
      const first = b.firstChild;
      if (!first || first.nodeType !== 3 || !first.nodeValue.startsWith('↩ Replying to')) return;
      // drop the marker from the visible text, keep everything after it as it was
      const cut = first.nodeValue.indexOf('\n\n');
      first.nodeValue = cut >= 0 ? first.nodeValue.slice(cut + 2) : first.nodeValue.replace(/^↩ Replying to [^\n]*\n*/, '');
      const q = document.createElement('button');
      q.type = 'button';
      q.className = 'tb-quote';
      q.innerHTML = `<b>${esc(m[1] === 'my' ? 'You' : m[1].replace(/'s$/, ''))}</b><span>${esc(m[2])}</span>`;
      q.addEventListener('click', (e) => { e.stopPropagation(); jumpTo(m[2]); });
      b.prepend(q);
    });
  }
  // desktop: a Reply button with each message's actions
  function replyButtons() {
    if (matchMedia('(hover: none)').matches) return;
    document.querySelectorAll('#msgInner .msg-row .msg-actions:not([data-tb-r])').forEach((a) => {
      a.dataset.tbR = '1';
      const row = a.closest('.msg-row');
      if (!row || (row.dataset.role !== 'user' && row.dataset.role !== 'assistant')) return;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'msg-action-btn tb-reply-btn';
      b.title = 'Reply';
      b.setAttribute('aria-label', 'Reply to this message');
      b.innerHTML = icon('ArrowTurnBackwardIcon', 13);
      b.addEventListener('click', (e) => { e.stopPropagation(); const seg = a.closest('.assistant-segment') || a; window.tbReply.set(seg); });
      a.prepend(b);
    });
  }
  // touch: swipe a message left to reply (right is the drawer's)
  (function swipeReply() {
    let g = null;
    const hScroll = (el) => { for (; el && el.id !== 'msgInner'; el = el.parentElement) { const ox = getComputedStyle(el).overflowX; if ((ox === 'auto' || ox === 'scroll') && el.scrollWidth > el.clientWidth + 2) return true; } return false; };
    addEventListener('touchstart', (e) => {
      g = null;
      if (e.touches.length !== 1) return;
      const el = e.target;
      if (!el.closest || !el.closest('#msgInner') || el.closest('a, button, input, textarea, video, audio, pre, code, .katex-display, table, [contenteditable="true"]') || hScroll(el)) return;
      const t = targetOf(el);
      if (!t) return;
      g = { x: e.touches[0].clientX, y: e.touches[0].clientY, t, on: false, dx: 0, past: false };
    }, { passive: true, capture: true });
    addEventListener('touchmove', (e) => {
      if (!g) return;
      const dx = e.touches[0].clientX - g.x, dy = e.touches[0].clientY - g.y;
      if (!g.on) {
        if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { g = null; return; }
        if (dx > -12 || Math.abs(dx) < Math.abs(dy) * 1.5) { if (dx > 12) g = null; return; }
        g.on = true;
        g.row = g.t.row;
        g.row.classList.add('tb-swiping');
        let ic = g.row.querySelector(':scope > .tb-swipe-ic');
        if (!ic) { ic = document.createElement('span'); ic.className = 'tb-swipe-ic'; ic.innerHTML = icon('ArrowTurnBackwardIcon', 18); g.row.appendChild(ic); }
        g.ic = ic;
      }
      if (e.cancelable) e.preventDefault();
      const pull = Math.max(-96, dx < -64 ? -64 + (dx + 64) * 0.35 : dx);
      g.dx = dx;
      g.row.style.transform = `translateX(${Math.round(pull)}px)`;
      const k = Math.min(1, -pull / 64);
      g.ic.style.opacity = String(k); g.ic.style.transform = `translateY(-50%) scale(${(0.6 + k * 0.4).toFixed(2)})`;
      const past = dx <= -64;
      if (past !== g.past) { g.past = past; g.ic.classList.toggle('is-ready', past); if (past) { try { navigator.vibrate && navigator.vibrate(6); } catch (_) {} } }
    }, { passive: false, capture: true });
    const end = () => {
      if (!g) return;
      const s = g; g = null;
      if (!s.on) return;
      s.row.style.transition = 'transform .26s cubic-bezier(.34,1.4,.64,1)';
      s.row.style.transform = '';
      if (s.ic) { s.ic.style.transition = 'opacity .2s ease'; s.ic.style.opacity = '0'; }
      setTimeout(() => { s.row.style.transition = ''; s.row.classList.remove('tb-swiping'); if (s.ic) s.ic.remove(); }, 280);
      if (s.past) setReply(s.t);
    };
    addEventListener('touchend', end, { capture: true, passive: true });
    addEventListener('touchcancel', end, { capture: true, passive: true });
  })();

  function sync() { settingsPages(); noKanban(); mic(); watchSend(); ctxBar(); confirmLook(); hookSend(); replyChat(); quotes(); replyButtons(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync, { once: true }); else sync();
  if (window.hxDom) window.hxDom.on(sync); else setInterval(sync, 1000);
  setTimeout(sync, 1500);
})();
