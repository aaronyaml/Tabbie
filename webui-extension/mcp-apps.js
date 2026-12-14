/* Tabbie — Connections (plain JS, no build step). Pairs with mcp-apps.css. Sidebar row under Scheduled,
 * address /connections: a tile per app with its own icon, Connect (blue) or Connected (grey: a menu to turn
 * it off for chats, check it, reconnect or disconnect), and Add custom (any MCP link, sign-in picked or
 * worked out). Settings → System's read-only MCP list points here.
 * Apps are MCP servers connected to Tabbie itself (sidecar mcp_apps.py), not to Claude Code or Codex:
 * connect once here and every chat can use them, whichever model runs it.
 *   Sign in (Notion, Linear, Meta Ads): the service's own sign-in page opens in this tab and comes back here.
 *   Client ID (Gmail, Calendar, Drive, Docs, Slack): the user's own OAuth client, steps shown inline.
 *   Token (GitHub, custom): a pasted key. Tokens go straight to the Keychain; this page never sees them again.
 * OAuth return: the sign-in page sends the browser to app-return.html, which keeps code + state in
 * sessionStorage and comes back here; this hands them to the sidecar, says how it went and reopens
 * Settings → Accounts.
 * No confirm()/alert() dialogs: disconnect confirms inline.
 */
(() => {
  'use strict';
  if (window.__hxApps) return;
  window.__hxApps = true;

  const API = 'api/extensions/cc-agents/sidecar/apps';
  const RETURN_KEY = 'hx-apps-return';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s || 14) : '');
  const redirectUri = () => location.origin + '/extensions/app-return.html';
  let box = null, data = null, err = '', busy = '', open = null, ask = null, loading = false;

  async function call(path, body) {
    const r = await fetch(API + path, body ? { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : { credentials: 'same-origin', cache: 'no-store' });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) { const e = new Error(j.error || (r.status === 404 ? 'Tabbie’s helper is out of date: restart it (bin/hub restart).' : 'Couldn’t reach Tabbie’s helper.')); e.status = r.status; throw e; }
    return j;
  }

  // ── OAuth return ─────────────────────────────────────────────────────────────────────────────────
  function toast(text, bad) {
    const t = document.createElement('div');
    t.className = 'hx-apps-toast' + (bad ? ' is-bad' : '');
    t.setAttribute('role', 'status');
    t.textContent = text;
    document.body.appendChild(t);
    setTimeout(() => t.classList.add('is-out'), 6000);
    setTimeout(() => t.remove(), 6500);
  }
  async function handleReturn() {  // app-return.html left the sign-in's code + state here and came back (full-page)
    let pend = null;
    try { pend = JSON.parse(sessionStorage.getItem('hx-apps-pending') || 'null'); sessionStorage.removeItem('hx-apps-pending'); sessionStorage.removeItem(RETURN_KEY); } catch (_) {}
    if (!pend || !String(pend.state || '').startsWith('tabbie-app.')) return;
    try {
      const j = await call('/callback', pend);
      toast(`${j.name || 'App'} connected. Every chat can use it now.`);
    } catch (e) { toast(e.message || 'Sign-in failed.', true); }
    openAccounts();
  }
  // ── render ───────────────────────────────────────────────────────────────────────────────────────
  
  // live check per connected app: GET apps/tools connects to it like a worker will and lists its tools
  // Signed in is not the same as reachable: a failed check keeps its last answer on screen (no flicker)
  // and is re-checked by itself (after 20 s, when the tab comes back, when the network returns), so a
  // blip during wake or a helper restart doesn't stay on "can't reach it" while chats can use the app.
  const probes = {};  // id -> {ok, tools, error} | 'loading'
  const prev = {};    // id -> last finished answer, shown while a re-check runs
  let retryT = 0;
  async function probe(id, force) {
    if (probes[id] === 'loading') return;
    if (probes[id] && probes[id] !== 'loading') prev[id] = probes[id];
    probes[id] = 'loading';
    try { probes[id] = await call('/tools?id=' + encodeURIComponent(id) + (force ? '&force=1' : '')); }
    catch (e) { probes[id] = { ok: false, error: e.status ? e.message : 'Couldn’t reach Tabbie’s helper.', helper: !e.status }; }
    prev[id] = probes[id];
    rerender();
    if (!probes[id].ok && !retryT) retryT = setTimeout(() => { retryT = 0; if (box && box.isConnected) recheckFailed(); }, 20000);
  }
  function probeAll(force) { ((data && data.apps) || []).filter((a) => a.connected).forEach((a) => probe(a.id, force)); }
  function recheckFailed() {
    ((data && data.apps) || []).filter((a) => a.connected && probes[a.id] && probes[a.id] !== 'loading' && !probes[a.id].ok)
      .forEach((a) => probe(a.id, true));
  }
  const shown = (id) => (probes[id] === 'loading' ? prev[id] : probes[id]);
  // The button tells the real state: Connected only once a check reached the app's tools (or while the
  // first check runs); a failed check says Can't reach / Signed out instead of Connected beside an error.
  function stateLabel(a) {
    if (!a.enabled) return 'Off';
    const p = shown(a.id);
    if (!p || p.ok) return 'Connected';
    if (/sign|connect it again/i.test(p.error || '')) return 'Signed out';
    return 'Can’t reach';
  }
  window.addEventListener('online', () => recheckFailed());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) recheckFailed(); });
  window.addEventListener('hx:helper-back', () => recheckFailed());
  function toolLine(a) {
    const p = shown(a.id);
    if (!p) return '<span class="hx-st-dim">Checking…</span>';
    if (probes[a.id] === 'loading' && !p.ok) return '<span class="hx-st-dim">Checking again…</span>';
    if (!p.ok) return `<span class="hx-apps-bad">${esc(p.error || 'can’t reach it')}</span>`;
    const n = (p.tools || []).length;
    return `<span class="hx-st-dim" title="${esc((p.tools || []).map((t) => t.name).join(', '))}">${n} tool${n === 1 ? '' : 's'}</span>`;
  }


  // ── Connections page: a tile per app, its own icon, Connect (blue) or Connected (grey, opens a menu) ──
  const FAV = 'api/extensions/cc-agents/sidecar/favicon?host=';
  let menu = null;  // id whose Connected menu is open
  function tile(a) {
    const isOpen = open === a.id || menu === a.id;
    let btn;
    if (!a.connected && !ready(a)) btn = '<span class="hxc-pill is-na">Not yet</span>';
    else if (busy === a.id) btn = signingIn
      ? `<span class="hx-st-dim">Signing in…</span><button type="button" class="hxc-btn" data-act="stop">Cancel</button>`
      : '<span class="hx-st-dim">Opening…</span>';
    else if (a.connected) btn = `<button type="button" class="hxc-btn is-done${/Connected|Off/.test(stateLabel(a)) ? '' : ' is-warn'}" data-act="menu" data-id="${esc(a.id)}" data-state="${esc(stateLabel(a))}" aria-expanded="${menu === a.id}">${stateLabel(a)}${icon('ArrowDown01Icon', 14)}</button>`;
    else btn = `<button type="button" class="hxc-btn ${open === a.id ? '' : 'is-primary'}" data-act="${a.auth === 'oauth' ? 'connect' : 'form'}" data-id="${esc(a.id)}">${open === a.id ? 'Cancel' : 'Connect'}</button>`;
    const letter = esc((a.name || '?').slice(0, 1).toUpperCase());
    // one line under the name, the same height on every tile: status when connected, else what it does
    // (a note, like "Ads only", replaces it; the full text is on hover)
    const sub = a.connected ? `${a.enabled ? '' : '<span class="hx-st-dim">Off for chats · </span>'}${toolLine(a)}`
      : a.error ? `<span class="hx-apps-bad">${esc(a.error)}</span>`
      : !ready(a) && a.auth === 'oauth_client' ? 'Needs a sign-in client first'
      : esc(a.short || a.what || (a.custom ? a.url : ''));
    const subTitle = a.connected ? '' : (a.error || a.note || a.what || a.url || '');
    const m = menu === a.id ? (ask === a.id
      ? `<div class="hxc-menu"><p>Disconnect ${esc(a.name)}? Chats stop using it and its sign-in is removed from this Mac.</p>`
        + `<div class="hxc-menu-b"><button type="button" class="hxc-btn" data-act="cancel">Keep</button><button type="button" class="hxc-btn is-danger" data-act="disconnect" data-id="${esc(a.id)}">Disconnect</button></div></div>`
      : `<div class="hxc-menu">`
        + `<label class="hxc-mi"><span>Use in chats</span><span class="hx-apps-switch"><input type="checkbox" data-act="toggle" data-id="${esc(a.id)}" ${a.enabled ? 'checked' : ''} aria-label="Let chats use ${esc(a.name)}"><span></span></span></label>`
        + `<button type="button" class="hxc-mi" data-act="check" data-id="${esc(a.id)}">${icon('RefreshIcon', 15)}<span>Check connection</span></button>`
        + (a.auth !== 'none' ? `<button type="button" class="hxc-mi" data-act="reconnect" data-id="${esc(a.id)}">${icon('Link01Icon', 15)}<span>Reconnect</span></button>` : '')
        + `<button type="button" class="hxc-mi is-danger" data-act="ask" data-id="${esc(a.id)}">${icon('Delete02Icon', 15)}<span>Disconnect</span></button></div>`) : '';
    return `<div class="hxc-tile${isOpen ? ' is-open' : ''}${a.connected ? ' is-on' : ''}" data-id="${esc(a.id)}">`
      + `<div class="hxc-tile-h"><span class="hxc-ic" data-l="${letter}">${a.icon ? `<img alt="" src="${FAV}${encodeURIComponent(a.icon)}" loading="lazy">` : letter}</span>`
      + `<div class="hxc-name"><b>${esc(a.name)}</b><span title="${esc(subTitle)}">${sub}</span></div>`
      + `<div class="hxc-act">${btn}</div></div>`
      + m + (open === a.id ? form(a) : '') + '</div>';
  }

  function form(a) {
    if (a.auth === 'token') {
      return `<form class="hx-apps-form" data-id="${esc(a.id)}">${a.help ? `<p class="hx-st-note">${esc(a.help)}</p>` : ''}`
        + `<label>Token<input name="token" type="password" autocomplete="off" spellcheck="false" required></label>`
        + `<div class="hx-apps-form-b"><button type="button" class="hxc-btn" data-act="cancel">Cancel</button><button class="hxc-btn is-primary" type="submit">Save</button></div></form>`;
    }
    const gid = a.group === 'google' && !a.client_id ? (data && data.google_client_id) || '' : (a.client_id || '');
    return `<form class="hx-apps-form" data-id="${esc(a.id)}">${a.help ? `<p class="hx-st-note">${esc(a.help)}</p>` : ''}`
      + `<div class="hx-apps-copy"><span class="hx-st-dim">Redirect URI</span><code>${esc(redirectUri())}</code><button type="button" class="hxc-btn" data-act="copy">Copy</button></div>`
      + `<label>Client ID<input name="client_id" autocomplete="off" spellcheck="false" value="${esc(gid)}" required></label>`
      + `<label><span>Client secret${gid ? ' <span class="hx-st-dim">(leave empty to reuse the saved one)</span>' : ''}</span><input name="client_secret" type="password" autocomplete="off" spellcheck="false"></label>`
      + `<div class="hx-apps-form-b"><button type="button" class="hxc-btn" data-act="cancel">Cancel</button><button class="hxc-btn is-primary" type="submit">Sign in</button></div></form>`;
  }

  function customForm() {
    if (open !== '+custom') return '';
    return `<form class="hx-apps-form hx-apps-custom" data-id="+custom"><div class="hx-sec-edit-h"><b>Add a custom app</b><button type="button" class="hx-sec-x" data-act="cancel" aria-label="Close">${icon('Cancel01Icon', 14) || '×'}</button></div>`
      + `<p class="hx-st-note">Any MCP server with a web link. Tabbie works out how it signs in, or pick it below.</p>`
      + `<label>Link<input name="url" type="url" inputmode="url" autocapitalize="off" spellcheck="false" placeholder="https://example.com/api/mcp" required></label>`
      + `<label><span>Name <span class="hx-st-dim">(optional)</span></span><input name="name" maxlength="40" placeholder="From the link"></label>`
      + `<label>Signs in with<select name="auth"><option value="auto">Work it out for me</option><option value="oauth">Its own sign-in page (OAuth)</option><option value="token">A token or API key</option><option value="oauth_client">My client ID (OAuth)</option><option value="none">Nothing, it’s open</option></select></label>`
      + `<label class="hx-apps-f-token" hidden>Token<input name="token" type="password" autocomplete="off" spellcheck="false"></label>`
      + `<div class="hx-apps-copy hx-apps-f-client" hidden><span class="hx-st-dim">Redirect URI</span><code>${esc(redirectUri())}</code><button type="button" class="hxc-btn" data-act="copy">Copy</button></div>`
      + `<label class="hx-apps-f-client" hidden>Client ID<input name="client_id" autocomplete="off" spellcheck="false"></label>`
      + `<label class="hx-apps-f-client" hidden><span>Client secret <span class="hx-st-dim">(if it has one)</span></span><input name="client_secret" type="password" autocomplete="off"></label>`
      + `<div class="hx-apps-form-b">${busy === '+custom' ? '<span class="hx-st-dim">Checking the link…</span>' : '<button class="hxc-btn is-primary" type="submit">Connect</button>'}</div></form>`;
  }

  // Can it be connected right now? A client-ID app (Google, Slack) needs an OAuth client nobody has set
  // up yet; those say "Not yet" and sit at the back.
  function ready(a) {
    if (a.auth === 'unavailable') return false;
    if (a.auth === 'oauth_client' && !a.custom) return !!(a.client_id || (a.group === 'google' && data && data.google_client_id));
    return true;
  }

  function render() {
    if (!box || box.contains(document.activeElement) && box.querySelector('form') && !render.force) return;
    render.force = false;
    const apps = (data && data.apps) || [];
    // built-in apps, plus custom ones once connected (an unfinished custom sign-in isn't a tile: add it again)
    const on = apps.filter((a) => a.connected);
    const off = apps.filter((a) => !a.connected && !a.custom).sort((x, y) => ready(y) - ready(x));
    // the same page frame as Skills, Scheduled, Todos…: a round Back button, then the big title with its action
    box.innerHTML = `<div class="hxc-top"><button type="button" class="hxc-ib" data-act="close" aria-label="Back to chats">${icon('ArrowLeft01Icon', 20)}</button></div>`
      + `<div class="hxc-body"><div class="hxc-head"><h1>Connections</h1><button type="button" class="hxc-btn is-primary" data-act="form" data-id="+custom" aria-label="Add a custom app">${icon('Add01Icon', 15)}<span>Add custom</span></button></div>`
      + `<p class="hxc-sub">Connect an app once and every chat can use it, whichever model you pick. No restart. Sign-ins stay in this Mac’s Keychain.</p>`
      + (err ? `<p class="hxc-err" role="alert">${esc(err)}</p>` : '')
      + (open === '+custom' ? `<div class="hxc-custom">${customForm()}</div>` : '')
      + (!data ? `<p class="hxc-sub">${loading ? 'Loading…' : ''}</p>`
        : (on.length ? `<h2>Connected</h2><div class="hxc-grid">${on.map(tile).join('')}</div>` : '')
          + `<h2>${on.length ? 'More apps' : 'Apps'}</h2><div class="hxc-grid">${off.map(tile).join('')}</div>`)
      + `</div>`;
  }
  const rerender = () => { render.force = true; render(); };

  async function load(forceProbe) {
    loading = true;
    try { data = await call(''); err = ''; } catch (e) { err = e.message; }
    loading = false;
    rerender();
    probeAll(!!forceProbe);
  }

  // ── actions ──────────────────────────────────────────────────────────────────────────────────────
  // Sign-in opens in a small window of its own (just the app's login page); Tabbie stays put behind it.
  // The home-screen app on iPhone has no such window (it would open Safari, which isn't signed in to
  // Tabbie), so there the sign-in takes over this view and comes back.
  const standalone = () => navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
  function popup() {
    if (standalone()) return null;
    const w = 520, h = 680, x = Math.max(0, (screen.availWidth - w) / 2), y = Math.max(0, (screen.availHeight - h) / 2);
    let win = null;
    try { win = window.open('', 'hx-app-signin', `popup=yes,width=${w},height=${h},left=${x},top=${y}`); } catch (_) {}
    if (win) {
      try {
        win.document.title = 'Sign in';
        win.document.body.style.cssText = 'margin:0;display:grid;place-items:center;min-height:100vh;font:15px system-ui;color:#888;background:Canvas';
        win.document.body.textContent = 'Opening sign-in…';
      } catch (_) {}
    }
    return win;
  }
  async function connect(body) {
    const win = popup();  // opened inside the click, so the browser doesn't block it
    busy = body.id || '+custom'; err = ''; rerender();
    try {
      const j = await call('/connect', { ...body, origin: location.origin });
      if (j.authorize_url) {
        if (win && !win.closed) {
          // app-return.html knows it's this window by the sign-in's state (sign-in pages often cut the
          // link between the windows, so window.name and opener can't be trusted)
          const st = new URL(j.authorize_url).searchParams.get('state') || '';
          try { localStorage.setItem('hx-apps-popup', JSON.stringify({ state: st, at: Date.now() })); } catch (_) {}
          win.location.replace(j.authorize_url);
          busy = j.id || busy; signingIn = true; rerender();
          return;
        }
        try { sessionStorage.setItem(RETURN_KEY, location.hash || ''); } catch (_) {}
        location.assign(j.authorize_url);
        return;
      }
      if (win) win.close();
      open = null; busy = '';
      if (j.id) delete probes[j.id];
      await load();
    } catch (e) { if (win) win.close(); busy = ''; err = e.message; rerender(); }
  }
  let signingIn = false;
  // app-return.html in the sign-in window hands code + state over (same origin) and closes itself
  async function finish(pend) {
    signingIn = false;
    if (!pend || !String(pend.state || '').startsWith('tabbie-app.')) return;
    busy = 'finishing'; rerender();
    try {
      const j = await call('/callback', pend);
      toast(`${j.name || 'App'} connected. Every chat can use it now.`);
      open = null;
      if (j.id) delete probes[j.id];
    } catch (e) { toast(e.message || 'Sign-in failed.', true); }
    busy = '';
    load();
  }
  const takeShared = () => {
    let pend = null;
    try { pend = JSON.parse(localStorage.getItem('hx-apps-pending') || 'null'); localStorage.removeItem('hx-apps-pending'); } catch (_) {}
    return pend;
  };
  try { new BroadcastChannel('hx-apps').onmessage = () => { const p = takeShared(); if (p) finish(p); }; } catch (_) {}
  addEventListener('storage', (e) => { if (e.key === 'hx-apps-pending' && e.newValue) { const p = takeShared(); if (p) finish(p); } });

  async function onClick(e) {
    const b = e.target.closest('[data-act]');
    if (!b || b.tagName === 'INPUT') return;
    const id = b.dataset.id, act = b.dataset.act;
    if (act === 'close') return closePage();
    if (act === 'menu') { menu = menu === id ? null : id; ask = null; open = null; rerender(); return; }
    if (act === 'check') { delete probes[id]; probe(id, true); return; }
    if (act === 'reconnect') {
      const a = (data.apps || []).find((x) => x.id === id) || {};
      menu = null;
      if (a.auth === 'oauth' || (a.custom && a.auth === 'oauth')) return connect({ id });
      open = id; rerender(); const f = box.querySelector('.hx-apps-form input'); if (f) f.focus(); return;
    }
    if (act === 'connect') return connect({ id });
    if (act === 'form') { open = open === id ? null : id; menu = null; err = ''; rerender(); const f = box.querySelector('.hx-apps-form input'); if (f) f.focus(); return; }
    if (act === 'cancel') { if (ask) ask = null; else { open = null; menu = null; } rerender(); return; }
    if (act === 'stop') { signingIn = false; busy = ''; try { localStorage.removeItem('hx-apps-popup'); } catch (_) {} rerender(); return; }
    if (act === 'ask') { ask = id; rerender(); return; }
    if (act === 'copy') { try { await navigator.clipboard.writeText(redirectUri()); b.textContent = 'Copied'; } catch (_) { b.textContent = 'Select it'; } return; }
    if (act === 'disconnect') {
      ask = null; menu = null;
      try { await call('/disconnect', { id }); } catch (x) { err = x.message; }
      return load();
    }
  }

  async function onChange(e) {
    const t = e.target;
    if (t.dataset && t.dataset.act === 'toggle') {
      try { await call('/toggle', { id: t.dataset.id, enabled: t.checked }); const a = data.apps.find((x) => x.id === t.dataset.id); if (a) a.enabled = t.checked; }
      catch (x) { err = x.message; }
      rerender();
      return;
    }
    if (t.name === 'auth') {
      const f = t.closest('form');
      f.querySelectorAll('.hx-apps-f-token').forEach((l) => { l.hidden = t.value !== 'token'; });
      f.querySelectorAll('.hx-apps-f-client').forEach((l) => { l.hidden = t.value !== 'oauth_client'; });
    }
  }

  async function onSubmit(e) {
    const f = e.target.closest('.hx-apps-form');
    if (!f) return;
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f).entries());
    f.querySelectorAll('input[type="password"]').forEach((i) => { i.value = ''; });  // never kept in the page
    const id = f.dataset.id;
    if (id === '+custom') return connect({ id: '', name: (v.name || '').trim(), url: (v.url || '').trim(), auth: v.auth, token: v.token, client_id: v.client_id, client_secret: v.client_secret });
    const a = (data.apps || []).find((x) => x.id === id) || {};
    if (a.auth === 'token') {
      busy = id; rerender();
      try { await call('/token', { id, token: v.token || '' }); open = null; } catch (x) { err = x.message; }
      busy = '';
      return load();
    }
    return connect({ id, client_id: v.client_id || '', client_secret: v.client_secret || '' });
  }

  // ── Settings → System → MCP Servers: upstream lists only the hub's config.yaml servers, read-only, and
  // says to edit config.yaml and restart. Point at Connections instead (live, no restart).
  function tidySystem() {
    const list = document.getElementById('mcpServerList');
    const field = list && list.closest('.settings-field');
    if (!field || field.dataset.hxApps) return;
    field.dataset.hxApps = '1';
    const desc = field.querySelector('[data-i18n="mcp_servers_desc"]');
    if (desc) { desc.removeAttribute('data-i18n'); desc.textContent = 'The hub’s own servers, from its config.yaml. Apps for your chats live in Connections: add one there and it works straight away.'; }
    const hint = field.querySelector('[data-i18n="mcp_restart_hint"]');
    if (hint) {
      hint.removeAttribute('data-i18n'); hint.textContent = '';
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'hx-st-btn is-primary'; b.textContent = 'Open Connections';
      b.addEventListener('click', () => openPage());
      hint.replaceWith(b);
    }
  }

  // ── the page itself: an overlay like Projects, beside the sidebar, at /connections ─────────────────
  const de = document.documentElement;
  const isOpen = () => de.classList.contains('hx-conn-open');
  function place() {
    if (!box) return;
    const sb = document.querySelector('aside.sidebar');
    const r = sb && innerWidth > 640 && sb.offsetParent ? sb.getBoundingClientRect() : null;
    box.style.left = `${r && r.width > 4 ? Math.round(r.right) : 0}px`;
  }
  function openPage() {
    if (!box) {
      box = document.createElement('div');
      box.id = 'hxConn';
      box.setAttribute('role', 'region');
      box.setAttribute('aria-label', 'Connections');
      box.addEventListener('click', onClick);
      box.addEventListener('change', onChange);
      box.addEventListener('submit', onSubmit);
      box.addEventListener('error', (e) => {  // no site icon: the app's first letter instead
        const i = e.target;
        if (i && i.tagName === 'IMG' && i.parentNode) i.parentNode.textContent = i.parentNode.dataset.l || '';
      }, true);
      document.body.appendChild(box);
    }
    if (window.hxStudio && window.hxStudio.isOpen && window.hxStudio.isOpen()) window.hxStudio.close({ keepChat: true });
    if (de.classList.contains('hx-proj-open') && window.hxProjects && window.hxProjects.close) window.hxProjects.close();
    if (window.switchPanel) { try { if (typeof _currentPanel !== 'undefined' && _currentPanel !== 'chat') window.switchPanel('chat', { fromRailClick: true }); } catch (_) {} }
    de.classList.add('hx-conn-open');
    place();
    rerender();
    load();
  }
  function closePage() {
    if (!isOpen()) return;
    de.classList.remove('hx-conn-open');
    open = null; menu = null; ask = null; err = '';
  }
  window.hxConnections = { open: openPage, close: closePage, isOpen };
  // anything else taking the main area (Projects, the studio, another panel) closes it
  new MutationObserver(() => {
    if (isOpen() && (de.classList.contains('hx-proj-open') || de.classList.contains('hx-studio-open'))) closePage();
  }).observe(de, { attributes: true, attributeFilter: ['class'] });
  document.addEventListener('click', (e) => {
    // real clicks only: upstream clicks list items itself while a page loads (that would close it on reload)
    if (isOpen() && e.isTrusted && e.target.closest && e.target.closest('.nav-tab, .rail-btn, .session-item, #btnNewChat, .hx-more-item, #settingsMenu .side-menu-item')) closePage();
  }, true);
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && isOpen() && !open && !menu) closePage(); else if (e.key === 'Escape' && (open || menu)) { open = null; menu = null; ask = null; rerender(); } });
  addEventListener('popstate', () => { if (isOpen() && !/^\/connections\/?$/.test(location.pathname)) closePage(); });
  addEventListener('resize', place);
  // the old Settings → Accounts → Apps link (settings-tidy's note) and full-page sign-in returns land here
  function openAccounts() { openPage(); }
  setInterval(() => { tidySystem(); if (isOpen()) place(); }, 800);

  // ── @ in the message box: pick a connected app (like ChatGPT's @). "@Notion …" tells the worker to use
  // it (mcp_apps.prompt_note); apps are used unasked too, the tag just makes it certain. ─────────────────
  let mBox = null, mItems = [], mSel = 0, mAt = -1, mLoaded = 0;
  const msgBox = () => document.getElementById('msg');
  async function mRefresh() {
    if (Date.now() - mLoaded < 60000) return;
    mLoaded = Date.now();
    try { data = await call(''); } catch (_) { mLoaded = 0; }
  }
  function mQuery(t) {  // "@no" right before the caret, at the start or after a space
    const before = t.value.slice(0, t.selectionStart || 0);
    if (t.selectionStart !== t.selectionEnd) return null;
    const m = /(^|\s)@([\w.-]{0,30})$/.exec(before);
    return m ? { q: m[2].toLowerCase(), at: before.length - m[2].length - 1 } : null;
  }
  function mClose() { if (mBox) { mBox.classList.remove('open'); mBox.innerHTML = ''; } mItems = []; mAt = -1; }
  function mShow(t) {
    const hit = mQuery(t);
    if (!hit) return mClose();
    const apps = ((data && data.apps) || []).filter((a) => a.connected && a.enabled);
    const q = hit.q;
    mItems = apps.filter((a) => !q || a.name.toLowerCase().includes(q) || a.id.includes(q))
      .sort((x, y) => (y.name.toLowerCase().startsWith(q) - x.name.toLowerCase().startsWith(q)) || x.name.localeCompare(y.name));
    if (!mItems.length && apps.length && q) return mClose();  // typing an email or a handle: stay out of the way
    mAt = hit.at;
    if (!mBox || !mBox.isConnected) {
      const dd = document.getElementById('cmdDropdown');
      mBox = document.createElement('div');
      mBox.id = 'hxMention';
      mBox.className = 'cmd-dropdown hx-mention';
      mBox.setAttribute('role', 'listbox');
      mBox.setAttribute('aria-label', 'Connected apps');
      mBox.addEventListener('mousedown', (e) => e.preventDefault());  // keep focus in the message box
      mBox.addEventListener('error', (e) => { const i = e.target; if (i && i.tagName === 'IMG' && i.parentNode) i.parentNode.textContent = (i.closest('[data-i]') ? mItems[+i.closest('[data-i]').dataset.i]?.name || '' : '').slice(0, 1); }, true);
      mBox.addEventListener('click', (e) => {
        const it = e.target.closest('[data-i]');
        if (it) return mPick(+it.dataset.i);
        if (e.target.closest('[data-open]')) { mClose(); openPage(); }
      });
      (dd ? dd.parentNode : t.parentNode).appendChild(mBox);
    }
    mSel = Math.min(mSel, Math.max(0, mItems.length - 1));
    mBox.innerHTML = `<div class="hx-mention-h">${apps.length ? 'Use an app' : 'No apps connected yet'}</div>`
      + mItems.map((a, i) => `<div class="cmd-item hx-mention-i${i === mSel ? ' selected' : ''}" role="option" aria-selected="${i === mSel}" data-i="${i}">`
        + `<span class="hxc-ic">${a.icon ? `<img alt="" src="${FAV}${encodeURIComponent(a.icon)}">` : esc(a.name.slice(0, 1))}</span>`
        + `<span class="hx-mention-t"><b>${esc(a.name)}</b><small>${esc(a.what || a.url || '')}</small></span></div>`).join('')
      + (apps.length ? '' : '<div class="cmd-item hx-mention-i" data-open="1"><span class="hx-mention-t"><b>Open Connections</b><small>Connect Notion, GitHub, Higgsfield and more</small></span></div>');
    mBox.classList.add('open');
  }
  function mPick(i) {
    const t = msgBox(), a = mItems[i];
    if (!t || !a || mAt < 0) return mClose();
    const end = t.selectionStart;
    const ins = '@' + a.name + ' ';
    t.value = t.value.slice(0, mAt) + ins + t.value.slice(end);
    const c = mAt + ins.length;
    t.setSelectionRange(c, c);
    mClose();
    t.dispatchEvent(new Event('input', { bubbles: true }));
    t.focus();
  }
  document.addEventListener('input', (e) => { if (e.target && e.target.id === 'msg') { mRefresh().then(() => mShow(e.target)); } }, true);
  document.addEventListener('focusin', (e) => { if (e.target && e.target.id === 'msg') mRefresh(); });
  document.addEventListener('focusout', (e) => { if (e.target && e.target.id === 'msg') setTimeout(mClose, 120); });
  document.addEventListener('keydown', (e) => {
    if (!e.target || e.target.id !== 'msg' || !mBox || !mBox.classList.contains('open')) return;
    const n = mItems.length;
    const stop = () => { e.preventDefault(); e.stopImmediatePropagation(); };
    if (e.key === 'Escape') { stop(); return mClose(); }
    if (!n) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { stop(); mSel = (mSel + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; mShow(e.target); return; }
    if ((e.key === 'Enter' && !e.shiftKey && !e.isComposing) || e.key === 'Tab') { stop(); mPick(mSel); }
  }, true);
  document.addEventListener('keyup', (e) => { if (e.target && e.target.id === 'msg' && /^Arrow(Left|Right)$|^Home$|^End$/.test(e.key)) mShow(e.target); });
  handleReturn();
  { const p = takeShared(); if (p) finish(p); }  // a sign-in window that finished while this page was reloading
})();
