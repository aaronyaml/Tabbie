/* Tabbie — sidebar laid out like ChatGPT's (plain JS, no build step). Pairs with sidebar.css.
 * Replaces the icon rail (desktop) and the drawer's icon row (phone). One left edge, one row height.
 *   Tabbie            [search]                 brand; search opens the chat filter
 *   New chat · Motion · Projects · Scheduled · Connections   (· Chats, when another panel is showing)
 *   Phone drawer: no brand row, just Home (a new chat) · Projects · More, then the chats (no project list);
 *   More is a page of tiles
 *   (Motion, Scheduled, Connections and every other panel).
 *   Projects:  each project (tap filters the list to it, tap again for all) · New project
 *   Recents ⋯  the chats, title only. A dot only while a chat has something you haven't seen
 *              (upstream's unread / needs-attention state); "Needs you" when it waits on an answer.
 * Upstream's controls stay in the page, hidden: every row here clicks the original (new chat, project
 * chip, project "+", source tabs, "Show N archived"), so filtering, menus and state are upstream's own.
 * Right-click / long-press on a project row opens that chip's own menu (rename, colour, spaces…).
 * Forks sit right under the chat they came from (newest fork first), the family where its newest member is.
 *   [A] Aaron · Settings   bottom left: Settings, then every other panel (Skills, Memory, Logs…).
 */
(() => {
  'use strict';
  if (window.__hxSidebar) return;
  window.__hxSidebar = true;

  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const $ = (s, r) => (r || document).querySelector(s);

  // Upstream's project chips, CLI/WebUI tabs and archived toggle are never shown: the rows above replace
  // them. They are taken out of the page the moment upstream adds them (a MutationObserver runs before the
  // browser paints), kept here detached so their own click handlers still work from our rows and menu.
  const stash = { bar: null, src: null, arch: null };
  const isArch = (c) => c.tagName !== 'A' && !c.classList.contains('session-item') && !c.classList.contains('hx-arch-row') && /^(show|hide)\s+(\d+\s+)?archived/i.test((c.textContent || '').trim());
  function pluck(list) {
    const got = new Set();
    for (const c of [...list.children]) {
      const k = c.classList.contains('project-bar') ? 'bar' : c.classList.contains('session-source-tabs') ? 'src' : isArch(c) ? 'arch' : '';
      if (!k) continue;
      stash[k] = c; c.remove(); got.add(k);
    }
    return got;
  }
  let listMo = null, watched = null;
  function watchList() {
    const list = $('#sessionList');
    if (!list || watched === list) return;
    watched = list;
    if (listMo) listMo.disconnect();
    // runs before the browser paints, so they never show. A full re-render (fresh rows added) that
    // didn't include one of them means upstream dropped it, so it's dropped here too.
    listMo = new MutationObserver((recs) => {
      const got = pluck(list);
      const rerender = recs.some((r) => [...r.addedNodes].some((n) => n.nodeType === 1 && (n.classList.contains('session-item') || !!n.querySelector('.session-item'))));
      if (rerender) for (const k of Object.keys(stash)) if (!got.has(k)) stash[k] = null;
      if (got.size || rerender) { if (nav) paint(); }
    });
    listMo.observe(list, { childList: true });
    pluck(list);
  }
  function chips() {
    const bar = stash.bar;
    if (!bar) return { bar: null, all: null, none: null, list: [], create: null };
    const all = [...bar.querySelectorAll('.project-chip')];
    return {
      bar,
      all: all.find((c) => !c.classList.contains('no-project') && !c.querySelector('span')) || null,
      none: all.find((c) => c.classList.contains('no-project')) || null,
      list: all.filter((c) => !c.classList.contains('no-project') && c.querySelector('span')),
      create: bar.querySelector('.project-create-btn'),
    };
  }
  const chipName = (c) => (c.querySelector('span:not(.color-dot)') || c).textContent.trim();
  function listExtras() {
    const tabs = stash.src ? [...stash.src.querySelectorAll('.session-source-tab')] : [];
    return { tabs };
  }

  // ── the nav block above the list ─────────────────────────────────────────
  let nav = null;
  function ensureNav() {
    const panel = $('#panelChat');
    const search = panel && panel.querySelector(':scope > .session-search');
    const list = $('#sessionList');
    if (!panel || !list) return;
    watchList();
    if (!nav) {
      nav = document.createElement('nav');
      nav.className = 'hx-side';
      nav.setAttribute('aria-label', 'Chats');
      nav.addEventListener('click', onClick);
      nav.addEventListener('contextmenu', onContext);
    }
    // the search field shows when opened from the header, or while it holds text
    if (search) search.classList.toggle('hx-search-open', searchOpen || !!($('#sessionSearch') || {}).value);
    if (nav.parentNode !== panel || nav.nextElementSibling !== list) list.before(nav);
    paint();
  }

  function paint() {
    if (!nav) return;
    const c = chips();
    const { tabs } = listExtras();
    const cli = tabs.find((t, i) => i > 0 && t.classList.contains('active'));
    const noneOn = !!(c.none && c.none.classList.contains('active'));
    const dotOf = (ch) => { const d = ch.querySelector('.color-dot'); return (d && d.style.background) || ''; };
    const projects = c.list.map((ch, i) => {
      const on = ch.classList.contains('active'), col = dotOf(ch);
      return `
      <button type="button" class="hx-side-row hx-proj-row hx-ph-noproj${on ? ' is-on' : ''}" data-act="proj" data-i="${i}" aria-pressed="${on}"${col ? ` style="--hx-proj:${esc(col)}"` : ''}>
        ${icon('Folder01Icon', 18)}<span>${esc(chipName(ch))}</span>${on ? `<i class="hx-proj-tick">${icon('Tick02Icon', 16)}</i>` : ''}</button>`;
    }).join('');
    // a project filter is on: the Recents header says so loudly, with one tap back to everything
    const act = c.list.find((ch) => ch.classList.contains('active'));
    const n = $('#sessionList') ? [...$('#sessionList').querySelectorAll('.session-item')].filter((r) => r.getClientRects().length).length : 0;
    const filter = act ? `
      <div class="hx-filter" style="--hx-proj:${esc(dotOf(act) || 'var(--hx-accent, #3054FD)')}" role="status">
        <span class="hx-filter-dot"></span>
        <span class="hx-filter-txt"><b>${esc(chipName(act))}</b><small>${n} chat${n === 1 ? '' : 's'} in this project</small></span>
        <button type="button" class="hx-filter-x" data-act="clearproj" aria-label="Show all chats">${icon('Cancel01Icon', 14)}<span>All chats</span></button>
      </div>` : '';
    const showing = cli ? cli.textContent.replace(/\s*\(\d+\)\s*$/, '') : noneOn ? 'Unassigned' : '';
    void projects;
    // no Projects list or Recents heading (as on the phone): projects sit in the Projects dropdown above, the
    // list options (other sessions, unassigned) behind the ⋯ in the brand row. What the list shows
    // when it isn't the plain one is said in one quiet line.
    listShowing = showing;
    const html = `${showing && !act ? `<div class="hx-side-h hx-side-rec"><span>Showing ${esc(showing)}</span></div>` : ''}${filter}`;
    if (nav.__html !== html) { nav.innerHTML = html; nav.__html = html; }
    ensureFrame();
    rememberProject();
  }
  // ── the project selection: remembered across reloads and pages, and what a new chat starts in ──────────
  // localStorage keeps the sidebar's project (or "Unassigned", or All). With no chat open, the composer's
  // workspace (and so the new chat) follows it: the project's own folder, or the plain default for All.
  const PF = 'hx-proj-filter';
  let restored = false, baseWs = null, baseAsked = false;
  const activeProj = () => { try { return typeof _activeProject !== 'undefined' ? _activeProject : null; } catch (_) { return null; } };
  const allProjects = () => { try { return typeof _allProjects !== 'undefined' && Array.isArray(_allProjects) ? _allProjects : []; } catch (_) { return []; } };
  function rememberProject() {
    // the project picked in the sidebar is for this visit only: a reload starts on All again
    if (!restored) { restored = true; try { localStorage.removeItem(PF); } catch (_) {} }
    if (!restored) {
      let saved = null;
      try { saved = localStorage.getItem(PF); } catch (_) {}
      const list = allProjects();
      if (!saved) { restored = true; }
      else if (list.length || performance.now() > 8000) {
        restored = true;
        let none = '__none__';
        try { if (typeof NO_PROJECT_FILTER !== 'undefined') none = NO_PROJECT_FILTER; } catch (_) {}
        const ok = saved === none || list.some((x) => x.project_id === saved);
        if (ok && activeProj() !== saved && typeof _setActiveProjectFilter === 'function') _setActiveProjectFilter(saved);
        if (!ok) try { localStorage.removeItem(PF); } catch (_) {}
      }
      if (!restored) return;
    }
    const cur = activeProj();
    newChatWorkspace(cur);
  }
  function newChatWorkspace(cur) {
    let sess = null;
    try { sess = typeof S !== 'undefined' ? S : null; } catch (_) {}
    if (!sess || sess.session) return;  // a chat is open: it keeps its own workspace
    if (baseWs === null) {
      if (!baseAsked) {
        baseAsked = true;
        fetch('api/settings', { credentials: 'same-origin' }).then((r) => r.json())
          .then((j) => { baseWs = (j && j.default_workspace) || sess._profileDefaultWorkspace || ''; newChatWorkspace(activeProj()); })
          .catch(() => { baseWs = sess._profileDefaultWorkspace || ''; });
      }
      return;
    }
    const proj = cur && allProjects().find((x) => x.project_id === cur);
    let ws = baseWs;
    if (proj && typeof _projectBindingsForNewSession === 'function') ws = (_projectBindingsForNewSession(proj) || {}).workspace || baseWs;
    if (ws && sess._profileDefaultWorkspace !== ws) {
      sess._profileDefaultWorkspace = ws;
      try { if (typeof syncWorkspaceDisplays === 'function') syncWorkspaceDisplays(); } catch (_) {}
    }
  }
  // A new chat starts fresh: the default workspace and no project, unless a project is picked in the sidebar
  // (then upstream's newSession fills in that project's bindings). The display above follows the sidebar on
  // each paint; this pins the chat that is actually created, so the last chat's project (the WebUI's
  // "last workspace", which boot can apply after the sidebar's last paint) never carries over.
  function pinNewChat() {
    if (typeof window.newSession !== 'function' || window.newSession.__hxFresh) return typeof window.newSession === 'function';
    const orig = window.newSession;
    const wrapped = async function (flash, options) {
      const opts = Object.assign({}, options || {});
      let sess = null;
      try { sess = typeof S !== 'undefined' ? S : null; } catch (_) {}
      const cur = activeProj();
      const fresh = sess && !sess.session && !sess._profileSwitchWorkspace
        && !('workspace' in opts) && !('project_id' in opts) && (!cur || !allProjects().some((x) => x.project_id === cur));
      if (fresh) {
        if (baseWs === null) {
          try { const j = await (await fetch('api/settings', { credentials: 'same-origin' })).json(); baseWs = (j && j.default_workspace) || ''; } catch (_) {}
        }
        if (baseWs) opts.workspace = baseWs;
        if (!cur) opts.project_id = null;
      }
      return orig.call(this, flash, opts);
    };
    wrapped.__hxFresh = true;
    window.newSession = wrapped;
    return true;
  }
  if (!pinNewChat()) { const t = setInterval(() => { if (pinNewChat()) clearInterval(t); }, 300); setTimeout(() => clearInterval(t), 30000); }

  // ── persistent top block + account footer (outside the panels, so they stay on every panel) ──
  const NAME = ((window.HX_LOCAL || {}).name || '').trim();
  let top = null, foot = null, searchOpen = false;
  const currentPanel = () => { try { return typeof _currentPanel !== 'undefined' ? _currentPanel : 'chat'; } catch (_) { return 'chat'; } };
  const studio = () => document.documentElement.classList.contains('hx-studio-open');
  const projOpen = () => document.documentElement.classList.contains('hx-proj-open');
  const connOpen = () => document.documentElement.classList.contains('hx-conn-open');
  const moreOpen = () => document.documentElement.classList.contains('hx-more-open');
  // phone drawer icons the bundled set lacks: a house (Home = a new chat) and four dots (More)
  const SVG = {
    home: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 10.6 12 3.8l8.5 6.8V19a1.6 1.6 0 0 1-1.6 1.6h-3.6v-5.4a1.2 1.2 0 0 0-1.2-1.2h-4.2a1.2 1.2 0 0 0-1.2 1.2v5.4H5.1A1.6 1.6 0 0 1 3.5 19z"/></svg>',
    more: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7.2" cy="7.2" r="3.2"/><circle cx="16.8" cy="7.2" r="3.2"/><circle cx="7.2" cy="16.8" r="3.2"/><circle cx="16.8" cy="16.8" r="3.2"/></svg>',
  };
  const DOTS3 = '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>';
  let projDrop = false, listShowing = '';
  // desktop Projects dropdown: each project (a tick on the one your next chat starts in), then the Projects page
  // and New project. Opens and closes by animating its height (CSS grid rows).
  function projMenu(c, dotOf) {
    const rows = c.list.map((ch, i) => {
      const on = ch.classList.contains('active'), col = dotOf(ch);
      return `<button type="button" class="hx-side-row hx-proj-row${on ? ' is-on' : ''}" data-act="proj" data-i="${i}" aria-pressed="${on}"${col ? ` style="--hx-proj:${esc(col)}"` : ''}>
        <i class="hx-proj-dot" aria-hidden="true"></i><span>${esc(chipName(ch))}</span>${on ? `<i class="hx-proj-tick">${icon('Tick02Icon', 16)}</i>` : ''}</button>`;
    }).join('');
    return `<div class="hx-proj-dd${projDrop ? ' is-open' : ''}" role="group" aria-label="Projects"><div class="hx-proj-dd-in">${rows}
      ${rows ? '' : '<p class="hx-proj-none">No projects yet</p>'}
      <button type="button" class="hx-side-row is-quiet" data-act="projects">${icon('DashboardSquare02Icon', 18)}<span>All projects</span></button>
      ${c.create || typeof _startProjectCreate === 'function' ? `<button type="button" class="hx-side-row is-quiet" data-act="newproj">${icon('FolderAddIcon', 18)}<span>New project</span></button>` : ''}</div></div>`;
  }
  function ensureFrame() {
    const sb = $('aside.sidebar');
    if (!sb) return;
    if (!top) {
      top = document.createElement('div');
      top.className = 'hx-side-frame-top';
      top.addEventListener('click', onClick);
    }
    const anchor = sb.querySelector(':scope > .panel-view');
    if (anchor && top.nextElementSibling !== anchor) anchor.before(top);
    const panel = currentPanel();
    const more = moreOpen();
    // Same rows as the phone drawer: Home (phone) / New chat (desktop), Projects, More. On desktop Projects is a
    // dropdown of the projects: pick one and your next chat starts in it (for this visit only), or open the
    // Projects page from its last row. Everything else (Motion, Scheduled, Connections, Skills…) is on More.
    const c = chips();
    const actCh = c.list.find((ch) => ch.classList.contains('active'));
    const rows = [
      ['home', SVG.home, 'Home', false, 'hx-ph-only'],
      ['new', 'Edit02Icon', 'New chat', false, 'hx-ph-hide'],
      ['projects', 'Briefcase01Icon', 'Projects', projOpen() && !more, 'hx-ph-only'],
      ['projdrop', 'Briefcase01Icon', 'Projects', projOpen() && !more, 'hx-ph-hide hx-proj-drop'],
      ['more', SVG.more, 'More', more],
    ];
    const dotOf = (ch) => { const d = ch.querySelector('.color-dot'); return (d && d.style.background) || ''; };
    const rowHtml = ([act, ic, label, on, cls]) => {
      const drop = act === 'projdrop';
      const extra = drop ? `${actCh ? `<em class="hx-proj-cur" style="--hx-proj:${esc(dotOf(actCh) || '#3054FD')}">${esc(chipName(actCh))}</em>` : ''}<i class="hx-proj-chev" aria-hidden="true">${icon('ArrowDown01Icon', 14)}</i>` : '';
      return `<button type="button" class="hx-side-row${on ? ' is-on' : ''}${cls ? ' ' + cls : ''}" data-act="${act}"${on ? ' aria-current="page"' : ''}${drop ? ` aria-expanded="${projDrop}"` : ''}>${ic.startsWith('<') ? ic : icon(ic, 18)}<span>${label}</span>${extra}</button>`
        + (drop ? projMenu(c, dotOf) : '');
    };
    const html = `<div class="hx-side-brand"><span class="hx-side-name">Tabbie</span>
        <button type="button" class="hx-side-ic hx-side-more${listShowing ? ' is-on' : ''}" data-act="menu" aria-haspopup="menu" aria-label="List options: other sessions, unassigned" title="Which chats to list">${DOTS3}</button>
        <button type="button" class="hx-side-ic" data-act="search" aria-label="Search chats" title="Search chats">${icon('Search01Icon', 18)}</button></div>
      <div class="hx-side-top">${rows.map(rowHtml).join('')}</div>`;
    if (top.__html !== html) {
      // keep a half-typed new project name across a repaint
      const typing = top.querySelector('.project-create-input');
      top.innerHTML = html; top.__html = html;
      if (typing) { const at = top.querySelector('[data-act="newproj"]'); if (at) { at.after(typing); } }
    }
    // Another panel (Settings, Scheduled, Skills…): the same round Back button as Motion and Projects,
    // top left of the page.
    let back = $('.hx-panel-back');
    if (panel !== 'chat') {
      if (!back) {
        back = document.createElement('button');
        back.type = 'button';
        back.className = 'hx-back hx-panel-back hx-main-back';
        back.dataset.act = 'back';
        back.setAttribute('aria-label', 'Back to chats');
        back.innerHTML = `${icon('ArrowLeft01Icon', 18)}<span>Back</span>`;
        back.addEventListener('click', onClick);
      }
      // the page's own top-left corner (main area), never inside the sidebar; on phones the title bar
      // already holds the menu button, so Back sits beside it there instead of floating over the page
      const tb = innerWidth <= 640 ? $('.app-titlebar') : null;
      const host = tb && tb.getClientRects().length ? tb : $('main.main');
      if (host && back.parentNode !== host) host.prepend(back);
    } else if (back) back.remove();

    if (!foot) {
      foot = document.createElement('div');
      foot.className = 'hx-side-foot';
      // the settings button opens Settings itself (the other pages are on More)
      foot.addEventListener('click', (e) => { const b = e.target.closest('[data-act="account"]'); if (!b) return; e.stopPropagation(); closeMenu(); if (moreOpen()) closeMore(); if (window.switchPanel) window.switchPanel('settings', { fromRailClick: true }); afterNav(); });
    }
    const resize = sb.querySelector(':scope > .resize-handle');
    if (foot.parentNode !== sb || (resize ? foot.nextElementSibling !== resize : sb.lastElementChild !== foot)) (resize ? resize.before(foot) : sb.appendChild(foot));
    const settingsOn = panel === 'settings';
    const fhtml = `<button type="button" class="hx-side-acct${settingsOn ? ' is-on' : ''}" data-act="account" aria-label="Settings">
        <span class="hx-side-av" aria-hidden="true">${esc((NAME || 'T').slice(0, 1).toUpperCase())}</span>
        <span class="hx-side-who"><b>${esc(NAME || 'Tabbie')}</b><small>Settings</small></span>${icon('Settings02Icon', 18)}</button>`;
    if (foot.__html !== fhtml) { foot.innerHTML = fhtml; foot.__html = fhtml; }
  }
  // Every rail panel except Chat and Settings (Scheduled has its own row), as upstream shows them.
  function railExtras() {
    const rail = $('nav.rail');
    if (!rail) return [];
    return [...rail.querySelectorAll(':scope > .nav-tab')].filter((b) => {
      if (/^hx(Motion|Proj|More)Rail$/.test(b.id)) return false;
      if (['chat', 'settings', 'tasks', 'kanban', 'logs'].includes(b.dataset.panel)) return false;
      if (!b.dataset.panel && !b.hasAttribute('data-dashboard-link')) return false;
      return !b.classList.contains('nav-tab-hidden') && b.style.display !== 'none';
    });
  }
  function openAccount(btn) {
    if (menu && menuFor === btn) return closeMenu();
    closeMenu();
    const items = [{ label: 'Settings', ic: 'Settings02Icon', go: () => window.switchPanel && window.switchPanel('settings', { fromRailClick: true }) }];
    railExtras().forEach((b, i) => {
      const svg = b.querySelector('svg');
      items.push({ label: b.getAttribute('aria-label') || b.dataset.tooltip || b.dataset.panel, svg: svg ? svg.outerHTML : '', go: () => b.click(), sep: i === 0 });
    });
    menu = document.createElement('div');
    menu.className = 'hx-more-menu hx-acct-menu';
    menu.setAttribute('role', 'menu');
    items.forEach((x) => {
      const it = document.createElement('button');
      it.type = 'button';
      it.className = 'hx-more-item' + (x.sep ? ' hx-sep' : '');
      it.setAttribute('role', 'menuitem');
      it.innerHTML = `<span class="hx-more-ic">${x.svg || icon(x.ic, 18)}</span><span>${esc(x.label)}</span>`;
      it.addEventListener('click', () => { closeMenu(); x.go(); afterNav(); });
      menu.appendChild(it);
    });
    document.body.appendChild(menu);
    const r = btn.getBoundingClientRect();
    if (innerWidth <= 640) menu.classList.add('is-sheet');
    else {
      menu.style.left = `${Math.round(r.left)}px`;
      menu.style.width = `${Math.round(Math.max(220, r.width))}px`;
      // anchored by its bottom edge just above the account button, so it stays above it whatever its rows
      // end up measuring (dropdowns.js restyles them after this)
      menu.style.top = 'auto';
      menu.style.bottom = `${Math.round(innerHeight - r.top + 6)}px`;
      menu.style.maxHeight = `${Math.round(Math.max(160, r.top - 14))}px`;
      menu.style.overflowY = 'auto';
      menu.style.transformOrigin = 'bottom left';
    }
    btn.setAttribute('aria-expanded', 'true');
    menuFor = btn;
    const first = menu.querySelector('.hx-more-item');
    if (first) first.focus({ preventScroll: true });
  }
  // On phones the sidebar is a drawer: close it after going somewhere.
  function afterNav() {
    setTimeout(() => { ensureFrame(); paint(); }, 60);
    if (innerWidth <= 640 && typeof window.dismissMobileSidebar === 'function') { try { window.dismissMobileSidebar(); } catch (_) {} }
  }

  // ── actions ──────────────────────────────────────────────────────────────
  function onClick(e) {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'more') { if (moreOpen() && innerWidth > 640) closeMore(); else openMore(); afterNav(); return; }
    if (act === 'projdrop') { projDrop = !projDrop; top.__html = ''; ensureFrame(); return; }
    if (moreOpen() && act !== 'search') closeMore();
    // Connections is an overlay (mcp-apps.js): its row opens it, every other row leaves it
    if (act === 'connections') { if (window.hxConnections) window.hxConnections.open(); afterNav(); return; }
    if (connOpen() && act !== 'search' && window.hxConnections) window.hxConnections.close();
    if (act === 'home') {
      // Home on the phone drawer: leave any page on top of the chat and start a new chat
      if (projOpen() && window.hxProjects && window.hxProjects.close) window.hxProjects.close();
      if (studio() && window.hxStudio && window.hxStudio.close) window.hxStudio.close({ keepChat: true });
    }
    if (act === 'new' || act === 'home') {
      // from another panel (Settings, Scheduled…) go back to the chat view first: upstream's new-chat
      // button only resets the chat, it doesn't switch panels
      const go = () => { const n = $('#btnNewChat'); if (n) n.click(); afterNav(); };
      if (currentPanel() !== 'chat' && window.switchPanel) Promise.resolve(window.switchPanel('chat', { fromRailClick: true })).then(go, go);
      else go();
      return;
    }
    if (act === 'back' || act === 'chats') { if (window.switchPanel) window.switchPanel('chat', { fromRailClick: true }); afterNav(); return; }
    if (act === 'motion') { const m = $('#hxMotionRail') || $('#hxMotionTab'); if (m) m.click(); afterNav(); return; }
    if (act === 'projects') { const p = $('#hxProjRail') || $('#hxProjTab'); if (p) p.click(); afterNav(); return; }
    if (act.startsWith('panel:')) { if (window.switchPanel) window.switchPanel(act.slice(6), { fromRailClick: true }); afterNav(); return; }
    if (act === 'search') {
      if (currentPanel() !== 'chat' && window.switchPanel) window.switchPanel('chat', { fromRailClick: true });
      searchOpen = true; ensureNav();
      setTimeout(() => { const i = $('#sessionSearch'); if (i) i.focus(); }, 30);
      return;
    }
    const c = chips();
    if (act === 'proj') {
      const ch = c.list[+b.dataset.i];
      if (!ch) return;
      (ch.classList.contains('active') && c.all ? c.all : ch).click();
      setTimeout(() => { top.__html = ''; paint(); }, 50);
      return;
    }
    if (act === 'clearproj') { if (c.all) c.all.click(); setTimeout(paint, 50); return; }
    if (act === 'newproj') {
      // upstream's own inline "Project name" field, placed in our row instead of its hidden chip bar
      const box = b.closest('.hx-proj-dd-in') || nav;
      if (typeof _startProjectCreate === 'function') { _startProjectCreate(box, b); const i = box.querySelector('.project-create-input'); if (i) { if (i.previousElementSibling !== b) b.after(i); i.focus(); } }
      else if (c.create) c.create.click();
      return;
    }
    if (act === 'menu') { e.stopPropagation(); openMenu(b); }
  }
  function onContext(e) {
    const b = e.target.closest('[data-act="proj"]');
    if (!b) return;
    const ch = chips().list[+b.dataset.i];
    if (!ch) return;
    e.preventDefault();
    const r = b.getBoundingClientRect();
    ch.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: e.clientX || r.left + 20, clientY: e.clientY || r.bottom, view: window }));
  }

  let menu = null, menuFor = null;
  function closeMenu() { if (menu) { const m = menu; if (window.hxPop && window.hxPop.close) window.hxPop.close(m, () => m.remove()); else m.remove(); menu = null; } if (menuFor) menuFor.setAttribute('aria-expanded', 'false'); menuFor = null; }
  function openMenu(btn) {
    if (menu && menuFor === btn) return closeMenu();
    closeMenu();
    const { tabs } = listExtras();
    const c = chips();
    // Which chats: Tabbie chats or CLI sessions (pick one). Then a switch that stays open while you flip
    // it: chats without a project.
    const radios = tabs.map((t) => ({ el: t, label: t.textContent.trim().replace(/^WebUI sessions/i, 'Tabbie chats'), on: t.classList.contains('active') }));
    const switches = [];
    if (c.none) switches.push({ key: 'none', label: 'Only chats without a project', on: c.none.classList.contains('active'),
      flip: () => { const x = chips(); const el = x.none && x.none.classList.contains('active') ? x.all : x.none; if (el) el.click(); } });
    menu = document.createElement('div');
    menu.className = 'hx-more-menu hx-rec-menu';
    menu.setAttribute('role', 'menu');
    radios.forEach((x) => {
      const it = document.createElement('button');
      it.type = 'button';
      it.className = 'hx-more-item hx-radio' + (x.on ? ' is-on' : '');
      it.setAttribute('role', 'menuitemradio');
      it.setAttribute('aria-checked', String(!!x.on));
      it.innerHTML = `<span>${esc(x.label)}</span><i class="hx-tick">${x.on ? icon('Tick02Icon', 16) : ''}</i>`;
      it.addEventListener('click', () => {
        closeMenu();
        if (x.on) return;
        x.el.click();
        setTimeout(paint, 80);
      });
      menu.appendChild(it);
    });
    switches.forEach((x, i) => {
      const it = document.createElement('button');
      it.type = 'button';
      it.className = 'hx-more-item hx-switch-item' + (i === 0 && radios.length ? ' hx-sep' : '');
      it.setAttribute('role', 'menuitemcheckbox');
      it.setAttribute('aria-checked', String(!!x.on));
      it.innerHTML = `<span>${esc(x.label)}</span><i class="hx-switch" aria-hidden="true"></i>`;
      it.addEventListener('click', () => {
        const on = it.getAttribute('aria-checked') !== 'true';
        it.setAttribute('aria-checked', String(on));
        x.flip();
        setTimeout(paint, 80);
      });
      menu.appendChild(it);
    });
    document.body.appendChild(menu);
    const r = btn.getBoundingClientRect();
    menu.style.left = `${Math.round(Math.max(8, Math.min(r.right - menu.offsetWidth, innerWidth - menu.offsetWidth - 8)))}px`;
    menu.style.top = `${Math.round(Math.min(r.bottom + 6, innerHeight - menu.offsetHeight - 8))}px`;
    btn.setAttribute('aria-expanded', 'true');
    menuFor = btn;
    const first = menu.querySelector('.hx-more-item');
    if (first) first.focus({ preventScroll: true });
  }
  document.addEventListener('pointerdown', (e) => { if (menu && !menu.contains(e.target) && !(menuFor && menuFor.contains(e.target))) closeMenu(); }, true);
  document.addEventListener('keydown', (e) => { if (menu && e.key === 'Escape') { const f = menuFor; closeMenu(); if (f) f.focus(); } });
  addEventListener('resize', closeMenu);

  // ── More (phone drawer): a page of tiles for everything the drawer no longer lists ─────────────
  // Motion, Scheduled, Connections, then every other panel (Skills, Memory, Insights…). Menu (top left)
  // opens the drawer over it, the gear opens Settings, the bar at the bottom searches chats.
  let moreEl = null;
  const TINTS = ['#3054FD', '#E06BFF', '#FF8A4C', '#7B5CFF', '#14A89A', '#F5A524', '#FF5C8A', '#2E9BFF'];
  function moreItems() {
    const items = [];
    if (!document.documentElement.classList.contains('hx-no-motion')) items.push({ label: 'Motion', ic: icon('Video01Icon', 30), go: () => { const m = $('#hxMotionRail') || $('#hxMotionTab'); if (m) m.click(); } });
    items.push({ label: 'Scheduled', ic: icon('Clock01Icon', 30), go: () => window.switchPanel && window.switchPanel('tasks', { fromRailClick: true }) });
    items.push({ label: 'Connections', ic: icon('Plug01Icon', 30), go: () => window.hxConnections && window.hxConnections.open() });
    railExtras().forEach((b) => {
      const svg = b.querySelector('svg');
      items.push({ label: b.getAttribute('aria-label') || b.dataset.tooltip || b.dataset.panel, ic: svg ? svg.outerHTML : '', go: () => b.click() });
    });
    return items;
  }
  function paintMore() {
    if (!moreEl) return;
    const items = moreItems();
    moreEl.__items = items;
    const html = `<div class="hx-more-top">
        <button type="button" class="hx-more-circ" data-more="menu" aria-label="Open menu"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 8h16M4 16h10"/></svg></button>
        <h1 class="hx-more-title">More</h1>
        <button type="button" class="hx-more-circ" data-more="settings" aria-label="Settings">${icon('Settings02Icon', 22)}</button></div>
      <div class="hx-more-grid">${items.map((x, i) => `<button type="button" class="hx-more-tile" data-more="tile" data-i="${i}" style="--t:${TINTS[i % TINTS.length]}">
        <span class="hx-more-tl">${esc(x.label)}</span><span class="hx-more-ti" aria-hidden="true">${x.ic}</span></button>`).join('')}</div>
      <div class="hx-more-foot"><span class="hx-more-glass" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
        <button type="button" class="hx-more-search" data-more="search">${icon('Search01Icon', 20)}<span>Search chats</span></button></div>`;
    if (moreEl.__html !== html) { moreEl.innerHTML = html; moreEl.__html = html; }
  }
  function openMore() {
    if (!moreEl) {
      moreEl = document.createElement('div');
      moreEl.id = 'hxMore';
      moreEl.setAttribute('role', 'region');
      moreEl.setAttribute('aria-label', 'More');
      moreEl.addEventListener('click', onMore);
    }
    // phone: a full-screen page; desktop: the main area beside the sidebar
    const host = innerWidth > 640 ? $('main.main') : document.body;
    if (host && moreEl.parentNode !== host) host.appendChild(moreEl);
    if (innerWidth > 640 && currentPanel() !== 'chat' && window.switchPanel) window.switchPanel('chat');
    if (projOpen() && window.hxProjects && window.hxProjects.close) window.hxProjects.close();
    if (connOpen() && window.hxConnections) window.hxConnections.close();
    if (studio() && window.hxStudio && window.hxStudio.close) window.hxStudio.close({ keepChat: true });
    document.documentElement.classList.add('hx-more-open');
    paintMore();
    moreEl.scrollTop = 0;
  }
  function closeMore() {
    if (!moreOpen()) return;
    document.documentElement.classList.remove('hx-more-open');
    setTimeout(() => ensureFrame(), 0);
  }
  function onMore(e) {
    const b = e.target.closest('[data-more]');
    if (!b) return;
    const k = b.dataset.more;
    if (k === 'menu') { if (typeof toggleMobileSidebar === 'function') toggleMobileSidebar(); return; }
    if (k === 'search') { const s = $('.gx-drawer-foot [data-gx="search"]'); if (s) s.click(); return; }
    closeMore();
    // the page opened from here: its Back button comes back to More rather than to a new chat
    fromMore = true;
    if (k === 'settings') { if (window.switchPanel) window.switchPanel('settings', { fromRailClick: true }); }
    else { const x = (moreEl.__items || [])[+b.dataset.i]; if (x) x.go(); }
    // upstream's rail click opens the phone drawer over the page it just opened (it's see-through glass now,
    // so taps meant for the page, like its Back button, landed on the drawer's rows): close it again
    shutDrawer(); setTimeout(shutDrawer, 0); setTimeout(shutDrawer, 250);
  }
  let fromMore = false;
  function shutDrawer() {
    if (innerWidth > 640 || !$('.sidebar.mobile-open') || typeof window.dismissMobileSidebar !== 'function') return;
    try { window.dismissMobileSidebar(); } catch (_) {}
  }
  // Back on a page opened from More (Settings, Scheduled, Skills, Connections, Projects, Motion…) returns to More.
  // Anywhere else you go (the drawer, a chat, New chat) forgets where you came from.
  document.addEventListener('click', (e) => {
    if (!fromMore || !e.target.closest) return;
    const back = e.target.closest('.hx-panel-back, [aria-label="Back to chats"]');
    if (back) {
      if (innerWidth > 640) { fromMore = false; return; }
      e.preventDefault(); e.stopImmediatePropagation();
      fromMore = false;
      if (connOpen() && window.hxConnections) window.hxConnections.close();
      const reopen = () => { openMore(); shutDrawer(); };
      if (currentPanel() !== 'chat' && window.switchPanel) Promise.resolve(window.switchPanel('chat')).then(reopen, reopen);
      else reopen();
      return;
    }
    if (e.target.closest('.sidebar, .session-item, #btnNewChat, #btnTitlebarNewChat, #btnHamburger, .gx-search')) fromMore = false;
  }, true);
  window.hxMore = { open: openMore, close: closeMore, isOpen: moreOpen };
  // Opening a chat puts the chat on screen, whatever page was up. The pages listen for a click on the row, but a
  // tap on a phone never makes one (upstream handles the touch itself), so this hooks the opening, not the tap.
  function showChat() {
    fromMore = false;
    closeMore();
    if (connOpen() && window.hxConnections) window.hxConnections.close();
    if (projOpen() && window.hxProjects && window.hxProjects.close) window.hxProjects.close();
    if (studio() && window.hxStudio && window.hxStudio.close) window.hxStudio.close({ keepChat: true });
    if (currentPanel() !== 'chat' && window.switchPanel) return Promise.resolve(window.switchPanel('chat')).catch(() => {});
    return Promise.resolve();
  }
  window.hxShowChat = showChat;
  (function hookOpen() {
    const open = window._openSidebarSession;
    if (typeof open !== 'function') return setTimeout(hookOpen, 300);
    if (open.__hxShow) return;
    const wrapped = async function () { await showChat(); return open.apply(this, arguments); };
    wrapped.__hxShow = true;
    window._openSidebarSession = wrapped;
  })();
  // anything else taking the main area closes it: another page opening, or a chat / row picked in the drawer
  new MutationObserver(() => {
    const de = document.documentElement.classList;
    if (moreOpen() && (de.contains('hx-proj-open') || de.contains('hx-studio-open') || de.contains('hx-conn-open'))) closeMore();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  document.addEventListener('click', (e) => {
    if (moreOpen() && e.isTrusted && e.target.closest && e.target.closest('.session-item, .hx-proj-row, .gx-new, #btnNewChat, #btnTitlebarNewChat, .hx-more-item')) closeMore();
  }, true);
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && moreOpen() && !$('.sidebar.mobile-open')) closeMore(); });
  addEventListener('resize', () => { if (!moreOpen() || !moreEl) return; const host = innerWidth > 640 ? $('main.main') : document.body; if (host && moreEl.parentNode !== host) host.appendChild(moreEl); });

  // ── forks sit right under the chat they came from ────────────────────────
  // Each family (a chat, its forks, forks of those) is one block, placed where its most recently
  // active member would be; under each chat its forks are newest first, indented one step.
  let meta = new Map(), metaAt = 0, metaBusy = false;  // sid -> {parent, updated}
  function loadMeta(force) {
    if (metaBusy || (!force && Date.now() - metaAt < 15000)) return;
    metaBusy = true;
    fetch('api/sessions', { credentials: 'same-origin', cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        const m = new Map();
        (d.sessions || d || []).forEach((x) => { if (x && x.session_id) m.set(x.session_id, { parent: x.parent_session_id || '', updated: Number(x.last_message_at || x.updated_at || 0) }); });
        meta = m; metaAt = Date.now(); groupForks();
      })
      .catch(() => {})
      .then(() => { metaBusy = false; });
  }
  function groupForks() {
    const list = $('#sessionList');
    if (!list || !meta.size) return;
    const rows = [...list.querySelectorAll('.session-item[data-sid]')].filter((r) => !r.closest('.session-child-session'));
    if (rows.length < 2) return;
    const bySid = new Map(rows.map((r) => [r.dataset.sid, r]));
    const parentOf = (sid) => { const p = (meta.get(sid) || {}).parent; return p && p !== sid && bySid.has(p) ? p : ''; };
    const kids = new Map();
    rows.forEach((r) => { const p = parentOf(r.dataset.sid); if (p) { if (!kids.has(p)) kids.set(p, []); kids.get(p).push(r.dataset.sid); } });
    if (!kids.size) { rows.forEach((r) => r.classList.remove('hx-fork')); return; }
    const upd = (sid) => (meta.get(sid) || {}).updated || 0;
    const rootOf = (sid) => { const seen = new Set(); while (parentOf(sid) && !seen.has(sid)) { seen.add(sid); sid = parentOf(sid); } return sid; };
    rows.forEach((r) => r.classList.toggle('hx-fork', !!parentOf(r.dataset.sid)));
    rows.forEach((r) => { const d = String(depthOf(r.dataset.sid, parentOf)); if (r.style.getPropertyValue('--hx-fork-depth') !== d) r.style.setProperty('--hx-fork-depth', d); });
    const done = new Set();
    rows.forEach((first) => {
      const root = rootOf(first.dataset.sid);
      if (done.has(root) || !kids.has(root)) return;
      done.add(root);
      // the family in order: root, then each chat followed by its forks (newest first)
      const order = [];
      const walk = (sid, seen) => {
        if (seen.has(sid)) return; seen.add(sid); order.push(sid);
        (kids.get(sid) || []).slice().sort((a, b) => upd(b) - upd(a)).forEach((k) => walk(k, seen));
      };
      walk(root, new Set());
      // `first` is the family's highest row in the list (rows are newest first): the block goes there
      let at = first;
      const already = order.every((sid, i) => i === 0 ? bySid.get(sid) === at : bySid.get(order[i - 1]).nextElementSibling === bySid.get(sid));
      if (already) return;
      order.forEach((sid) => { const r = bySid.get(sid); if (r === at) return; at.after(r); at = r; });
      // the root itself may sit lower: put it first, then re-chain
      const head = bySid.get(order[0]);
      if (head !== first) {
        first.before(head);
        let prev = head;
        order.slice(1).forEach((sid) => { const r = bySid.get(sid); if (prev.nextElementSibling !== r) prev.after(r); prev = r; });
      }
    });
  }
  function depthOf(sid, parentOf) { let d = 0; const seen = new Set(); while (parentOf(sid) && !seen.has(sid) && d < 4) { seen.add(sid); sid = parentOf(sid); d++; } return d; }

  // ── rows waiting on you (question / plan to approve) ─────────────────────
  let inbox = new Map(), inboxAt = 0;
  function loadInbox() {
    if (Date.now() - inboxAt < 20000) return;
    inboxAt = Date.now();
    fetch('api/extensions/cc-agents/sidecar/inbox', { credentials: 'same-origin', cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (!j) return; inbox = new Map((j.items || []).map((x) => [x.session, x.kind])); tagRows(); })
      .catch(() => {});
  }
  function tagRows() {
    document.querySelectorAll('#sessionList .session-item[data-sid]').forEach((row) => {
      const kind = inbox.get(row.dataset.sid);
      let tag = row.querySelector('.hx-need-tag');
      if (!kind) { if (tag) tag.remove(); return; }
      const txt = kind === 'plan' ? 'Approve' : 'Needs you';
      if (!tag) {
        tag = document.createElement('span');
        tag.className = 'hx-need-tag';
        const time = row.querySelector('.session-time');
        if (time) time.before(tag); else (row.querySelector('.session-title-row') || row).appendChild(tag);
      }
      if (tag.textContent !== txt) tag.textContent = txt;
    });
  }

  function searchLabel() {
    const i = $('#sessionSearch');
    if (i && i.placeholder !== 'Search chats') { i.removeAttribute('data-i18n-placeholder'); i.placeholder = 'Search chats'; }
  }
  // ── pages upstream draws only in the sidebar (Todos): shown as a real page in the main area instead,
  // with the chat list staying in the sidebar. The panel node itself moves (ids and upstream code keep
  // working) and goes back to its place when another page opens.
  let pageHost = null, moved = null, slot = null;
  const cap = (x) => x.charAt(0).toUpperCase() + x.slice(1);
  function sidePage() {
    const p = currentPanel();
    const main = $('main.main');
    if (!main) return;
    const want = p && p !== 'chat' && !document.getElementById('main' + cap(p)) ? document.getElementById('panel' + cap(p)) : null;
    if (moved && moved !== want) { if (slot && slot.parentNode) slot.replaceWith(moved); moved = null; slot = null; }
    if (want && moved !== want) {
      if (!pageHost) { pageHost = document.createElement('div'); pageHost.id = 'hxSidePage'; pageHost.className = 'main-view'; }
      if (pageHost.parentNode !== main) main.append(pageHost);
      slot = document.createComment('hx-side-page');
      want.replaceWith(slot);
      pageHost.append(want);
      moved = want;
    }
    document.documentElement.classList.toggle('hx-side-page', !!moved);
  }
  // ── list pages (Scheduled, Skills, Memory, Spaces, Profiles, Logs): upstream keeps the list in the sidebar and
  // the chosen item in the main area, so on a phone the page was an empty "pick one from the sidebar" and the
  // list only showed by opening the drawer. The list moves into the page itself (the node moves, so upstream's
  // ids and handlers keep working; it goes back when another page opens):
  //   desktop: list column on the left of the page, the item on the right; the sidebar keeps the chats
  //   phone:   the list fills the page; picking an item shows it, Back returns to the list
  const LIST = { tasks: 'Scheduled', skills: 'Skills', memory: 'Memory', workspaces: 'Spaces', profiles: 'Agent profiles', logs: 'Logs' };
  let il = null;  // {panel, list, main, slot, mo}
  let ilDetail = false;
  function listPage() {
    const p = currentPanel();
    const root = document.documentElement;
    const list = LIST[p] ? document.getElementById('panel' + cap(p)) : null;
    const main = LIST[p] ? document.getElementById('main' + cap(p)) : null;
    const want = list && main ? p : '';
    if (il && il.panel !== want) {
      if (il.slot && il.slot.parentNode) il.slot.replaceWith(il.list);
      il.list.classList.remove('hx-il-list'); il.main.classList.remove('hx-il', 'hx-il-detail', 'hx-il-stack');
      if (il.mo) il.mo.disconnect();
      il = null;
    }
    if (want && !il) {
      const slot = document.createComment('hx-list-page');
      list.replaceWith(slot);
      main.prepend(list);
      list.classList.add('hx-il-list');
      main.classList.add('hx-il');
      main.classList.toggle('hx-il-stack', p === 'logs');
      main.dataset.hxTitle = LIST[p];
      ilDetail = false;
      // the item side changing (an item opened, a form shown) means "show the item" on phones
      const mo = new MutationObserver((recs) => {
        if (!il || recs.every((r) => il.list.contains(r.target))) return;
        const body = main.querySelector(':scope > .main-view-body');
        const empty = main.querySelector(':scope > .main-view-empty');
        const open = !!(body && body.style.display !== 'none' && (!empty || empty.style.display === 'none'));
        if (open && !ilDetail) { ilDetail = true; main.classList.add('hx-il-detail'); main.scrollTop = 0; }
        if (!open && ilDetail) { ilDetail = false; main.classList.remove('hx-il-detail'); }
      });
      mo.observe(main, { subtree: true, childList: true, attributes: true, attributeFilter: ['style', 'hidden'] });
      il = { panel: p, list, main, slot, mo };
    }
    root.classList.toggle('hx-il-on', !!il);
    if (il) {
      il.main.classList.toggle('hx-il-detail', ilDetail);
      // the empty side's hint pointed at the sidebar; the list is right beside it now
      il.main.querySelectorAll(':scope > .main-view-empty p, :scope > .main-view-empty div').forEach((t) => {
        if (t.children.length || !/from the sidebar/.test(t.textContent)) return;
        t.textContent = t.textContent.replace(/from the sidebar/, innerWidth > 640 ? 'from the list' : 'from the list above');
      });
    }
  }
  // phone: Back on an opened item goes to the list first (before the page's own Back, which leaves the page)
  addEventListener('click', (e) => {
    if (!il || !ilDetail || il.panel === 'logs' || innerWidth > 640 || !e.target.closest) return;  // Logs is one page, no list/item step
    if (!e.target.closest('.hx-panel-back, [aria-label="Back to chats"]')) return;
    e.preventDefault(); e.stopImmediatePropagation();
    ilDetail = false; il.main.classList.remove('hx-il-detail'); il.main.scrollTop = 0;
  }, true);
  // switchPanel is async: the panel name changes after the classes the watcher sees, so run once it has settled
  (function hookSwitch() {
    const sp = window.switchPanel;
    if (typeof sp !== 'function') return setTimeout(hookSwitch, 300);
    if (sp.__hxList) return;
    const wrapped = function () {
      const r = sp.apply(this, arguments);
      Promise.resolve(r).then(() => { listPage(); setTimeout(listPage, 120); }, () => {});
      return r;
    };
    wrapped.__hxList = true;
    window.switchPanel = wrapped;
  })();
  window.hxListPage = { isDetail: () => !!(il && ilDetail), panel: () => (il ? il.panel : '') };

  // panel switches only flip classes, which the shared page watcher ignores
  (function watchPanels() {
    const sb = $('aside.sidebar');
    if (!sb) return setTimeout(watchPanels, 200);
    let q = 0;
    new MutationObserver(() => { if (!q) q = setTimeout(() => { q = 0; sync(); }, 16); })
      .observe(sb, { attributes: true, attributeFilter: ['class'], subtree: true });
  })();

  // ── chats archived before Tabbie dropped the archive: one row at the end of the list deletes them all (after
  // asking), then it's gone for good ──
  (function oldArchive() {
    let left = null, row = null, busy = false;
    const word = (n) => `${n} archived chat${n === 1 ? '' : 's'}`;
    async function count() {
      try {
        const r = await fetch('api/sessions?include_archived=1&archived_limit=500', { credentials: 'same-origin' });
        if (!r.ok) return;
        left = ((await r.json()).sessions || []).filter((s) => s.archived && s.session_id && !s.read_only && !(typeof _isExternalSession === 'function' && _isExternalSession(s))).map((s) => s.session_id);
        place();
      } catch (_) {}
    }
    function place() {
      const list = $('#sessionList');
      if (!list || !left || !left.length) { if (row) row.remove(); return; }
      if (!row) {
        row = document.createElement('button');
        row.type = 'button'; row.className = 'hx-old-arch';
        row.addEventListener('click', go);
      }
      if (!busy) row.textContent = `Delete ${word(left.length)}`;
      if (list.querySelector('.session-item') && list.lastElementChild !== row) list.append(row);
    }
    async function go() {
      if (busy || typeof window.showConfirmDialog !== 'function') return;
      if (!await window.showConfirmDialog({ title: `Delete ${word(left.length)}?`, message: 'They go for good. Your other chats stay.', confirmLabel: 'Delete', danger: true })) return;
      busy = true; row.disabled = true;
      const all = left.slice(), failed = [];
      for (let i = 0; i < all.length; i++) {
        row.textContent = `Deleting ${i + 1} of ${all.length}…`;
        try {
          const r = await fetch('api/session/delete', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: all[i] }) });
          if (!r.ok) failed.push(all[i]);
        } catch (_) { failed.push(all[i]); }
      }
      busy = false; row.disabled = false; left = failed; place();
      if (typeof window.showToast === 'function') window.showToast(failed.length ? `${word(failed.length)} couldn’t be deleted: tap to try again` : 'Archived chats deleted', 3500);
    }
    (function watch() {
      const list = $('#sessionList');
      if (!list) return setTimeout(watch, 500);
      new MutationObserver(place).observe(list, { childList: true });
      setTimeout(count, 2500); // after the list itself has loaded
    })();
  })();

  // ── the chat list while it loads: placeholder rows and a word on what's happening, never a blank list ──
  let loadEl = null, loadTick = 0;
  function listLoading() {
    const list = $('#sessionList');
    const SL = window.__hxSessLoad;
    if (!list || !SL) return;
    const empty = !list.querySelector('.session-item');
    const show = empty && !SL.done && (SL.pending > 0 || !SL.failed);
    if (!show) { if (loadEl) { loadEl.remove(); loadEl = null; } clearInterval(loadTick); loadTick = 0; return; }
    if (!loadEl) {
      loadEl = document.createElement('div');
      loadEl.className = 'hx-list-loading';
      loadEl.setAttribute('role', 'status');
      loadEl.innerHTML = `${'<i></i>'.repeat(6)}<p></p>`;
    }
    const secs = SL.since ? (Date.now() - SL.since) / 1000 : 0;
    const msg = SL.failed ? 'Couldn’t load your chats. Retrying…'
      : secs > 20 ? 'Still going. The first load after a restart reads every Claude Code session once; it’s quick after that.'
      : secs > 4 ? 'Getting your chats ready (first load after a restart)…' : 'Loading chats…';
    const p = loadEl.querySelector('p');
    if (p.textContent !== msg) p.textContent = msg;
    if (loadEl.parentNode !== list.parentNode || loadEl.nextElementSibling !== list) list.before(loadEl);
    if (!loadTick) loadTick = setInterval(listLoading, 1000);
  }
  addEventListener('hx-sessload', () => requestAnimationFrame(listLoading));

  // ── child chats under a chat (upstream's nested list) ─────────────────────
  // Upstream nests some forks inside their parent's row as plain text ("-> Title (fork) - 1d") behind a
  // blue "1 child" toggle. Tabbie shows every fork the same way (see groupForks): its own row under the
  // chat, indented, with the branch icon. So the nested list is always open, its toggle hidden, and each
  // entry drawn like those rows.
  const KID = /^->\s*(.*?)\s+-\s+([^-]+)$/;
  const opened = new Set();
  function tidyKids() {
    document.querySelectorAll('#sessionList .session-child-count').forEach((c) => {
      const row = c.closest('.session-item');
      if (!row) return;
      const open = !!row.querySelector('.session-child-sessions');
      row.classList.toggle('hx-has-kids-open', open);
      if (!open && !opened.has(row.dataset.sid)) { opened.add(row.dataset.sid); c.click(); }
    });
    document.querySelectorAll('#sessionList .session-child-session-main, #sessionList .session-lineage-segment').forEach((b) => {
      if (b.querySelector('input')) return;  // being renamed
      const m = KID.exec((b.textContent || '').trim());
      if (!m) return;
      const title = m[1].replace(/\s*\(fork\)(?=\s|$)/i, '').trim() || 'Untitled';
      b.innerHTML = `<span class="hx-kid-ico">${icon('GitBranchIcon', 12)}</span><span class="hx-kid-t">${esc(title)}</span>`;
      b.title = `${title} · ${m[2].trim()}`;
    });
  }

  function sync() { if (moreOpen() && innerWidth > 640 && currentPanel() !== 'chat') closeMore(); listLoading(); sidePage(); listPage(); ensureFrame(); ensureNav(); searchLabel(); loadInbox(); tagRows(); loadMeta(); groupForks(); tidyKids(); if (moreOpen()) paintMore(); }
  // the filter closes again when it's emptied and loses focus
  document.addEventListener('focusout', (e) => {
    if (e.target && e.target.id === 'sessionSearch' && !e.target.value) setTimeout(() => { searchOpen = false; ensureNav(); }, 120);
  });
  document.documentElement.classList.add('hx-gpt-side');
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync); else sync();
  if (window.hxDom) window.hxDom.on(sync); else setInterval(sync, 1000);
  addEventListener('hx-motion-ready', () => ensureFrame());
  // Chip/tab clicks only flip classes: repaint the highlight shortly after any click in the sidebar.
  document.addEventListener('click', (e) => { if (e.target.closest && e.target.closest('.sidebar, .rail, .hx-more-menu')) setTimeout(() => { ensureFrame(); paint(); }, 80); }, true);
})();
