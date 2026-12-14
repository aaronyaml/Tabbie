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
    ['session_title_regenerate', 'Regenerate title'], ['session_unshare', 'Stop sharing']];
  const DROP_RE = /^(copy (share )?link|share( conversation| link| publicly)?|stop sharing|export( as)? (html|markdown|json)|export|regenerate title|new title)$/i;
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

  function sync() { settingsPages(); noKanban(); mic(); watchSend(); ctxBar(); confirmLook(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync, { once: true }); else sync();
  if (window.hxDom) window.hxDom.on(sync); else setInterval(sync, 1000);
  setTimeout(sync, 1500);
})();
