/* Tabbie: the pages under More, one look (pairs with tabbie-pages.css). Upstream draws these lists; this only
 * adds the small pieces CSS can't: a coloured initial on each agent profile and space, "(default)" and "Active"
 * as pills, and on Todos a progress card, a status chip per task (no raw "in_progress") and a mascot empty state.
 * Nothing upstream reads is changed or removed: each list is decorated after it renders (a MutationObserver on
 * the list itself), and decoration is idempotent, so a re-render just gets decorated again. */
(() => {
  'use strict';
  if (window.__hxTabbiePages) return;
  window.__hxTabbiePages = true;

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // the More tiles' palette, as gradients: a name always gets the same one
  const AV = ['#3054FD,#7B5CFF', '#7B5CFF,#E06BFF', '#E06BFF,#FFBA82', '#14A89A,#3054FD', '#FF8A4C,#E06BFF', '#2E9BFF,#14A89A'];
  const avFor = (name) => { let h = 0; for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return `linear-gradient(135deg,${AV[h % AV.length]})`; };
  const initial = (name) => (String(name || '?').replace(/^[^a-z0-9]+/i, '').charAt(0) || '?').toUpperCase();
  const avatar = (name) => `<span class="tp-av" aria-hidden="true" style="--tp-av:${avFor(name)}">${esc(initial(name))}</span>`;

  // ── Agent profiles: an initial, the running dot on its corner, pills for default / active ──
  function profiles(box) {
    box.querySelectorAll('.profile-card').forEach((card) => {
      const head = card.querySelector('.profile-card-header');
      if (head && card.dataset.name && !head.querySelector('.tp-av')) head.insertAdjacentHTML('afterbegin', avatar(card.dataset.name));
      const dot = card.querySelector('.profile-opt-badge');
      if (dot && dot.parentNode !== card) card.prepend(dot);
      const name = card.querySelector('.profile-card-name');
      if (!name) return;
      name.querySelectorAll(':scope > span[style]').forEach((s) => {
        const st = s.getAttribute('style') || '';
        if (/opacity/.test(st)) { s.removeAttribute('style'); s.className = 'tp-pill'; s.textContent = s.textContent.replace(/[()]/g, '').trim() || 'default'; s.textContent = s.textContent.charAt(0).toUpperCase() + s.textContent.slice(1); }
        else if (/--link/.test(st)) { s.removeAttribute('style'); s.className = 'tp-pill is-active'; s.textContent = s.textContent.trim().charAt(0).toUpperCase() + s.textContent.trim().slice(1).toLowerCase(); }
      });
    });
  }

  // ── Spaces: an initial per space ──
  function spaces(box) {
    box.querySelectorAll('.ws-row').forEach((row) => {
      const info = row.querySelector('.ws-row-info');
      if (!info || row.querySelector('.tp-av')) return;
      const n = row.querySelector('.ws-row-name');
      info.insertAdjacentHTML('beforebegin', avatar(n ? n.firstChild && n.firstChild.textContent : row.dataset.path));
    });
  }

  // ── Todos: title + sub, progress, a chip per task, the mascot when there's nothing ──
  const LABEL = { completed: 'Done', in_progress: 'In progress', pending: 'To do', cancelled: 'Cancelled' };
  function statusOf(row) {
    const m = row.querySelector('.todos-meta');
    const t = m ? m.textContent.split('·').pop().trim().toLowerCase() : '';
    return LABEL[t] ? t : 'pending';
  }
  function todos() {
    const panel = document.getElementById('panelTodos');
    const list = document.getElementById('todoPanel');
    if (!panel || !list) return;
    const head = panel.querySelector(':scope > .panel-head');
    if (head && !head.querySelector('.tp-sub')) {
      const t = head.querySelector('span');
      if (t) { t.removeAttribute('data-i18n'); t.textContent = 'Todos'; }
      head.insertAdjacentHTML('beforeend', '<span class="tp-sub">The task list Tabbie keeps while it works on this chat.</span>');
    }
    const rows = [...list.querySelectorAll('.todos-row')];
    let done = 0;
    rows.forEach((row) => {
      const st = statusOf(row);
      if (st === 'completed') done++;
      if (row.dataset.st !== st) row.dataset.st = st;
      let chip = row.querySelector('.tp-chip');
      if (!chip) { chip = document.createElement('span'); chip.className = 'tp-chip'; row.append(chip); }
      if (chip.textContent !== LABEL[st]) chip.textContent = LABEL[st];
    });
    let prog = panel.querySelector('.tp-prog');
    if (rows.length) {
      if (!prog) { prog = document.createElement('div'); prog.className = 'tp-prog'; list.before(prog); }
      const pct = Math.round((done / rows.length) * 100);
      const html = `<div class="tp-prog-h"><span><b>${done}</b> of ${rows.length} done</span><span>${pct}%</span></div><div class="tp-prog-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="Tasks done"><i style="--p:${pct}%"></i></div>`;
      if (prog.__h !== html) { prog.innerHTML = html; prog.__h = html; }
    } else {
      if (prog) prog.remove();
      const only = list.firstElementChild;
      if (only && !only.classList.contains('tp-empty') && list.children.length === 1 && !only.querySelector('.todos-row')) {
        only.className = 'tp-empty'; only.removeAttribute('style');
        only.innerHTML = '<b>No tasks yet</b><span>When Tabbie plans a bigger job in this chat, its steps show up here as it works through them.</span>';
      }
    }
  }

  // watch each list once it exists (upstream re-renders with innerHTML; our own edits don't loop: they're idempotent)
  const WATCH = [['profilesPanel', profiles], ['workspacesPanel', spaces], ['todoPanel', todos]];
  const watched = new WeakSet();
  let busy = false;
  function run(el, fn) { if (busy) return; busy = true; try { fn(el); } finally { busy = false; } }
  function scan() {
    for (const [id, fn] of WATCH) {
      const el = document.getElementById(id);
      if (!el) continue;
      run(el, fn);
      if (watched.has(el)) continue;
      watched.add(el);
      new MutationObserver(() => { if (!busy) requestAnimationFrame(() => run(el, fn)); }).observe(el, { childList: true, subtree: true });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', scan); else scan();
  // panels are shown later (and Todos moves into the page): re-scan when the page changes
  new MutationObserver(scan).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  window.hxTabbiePages = { scan };
})();
