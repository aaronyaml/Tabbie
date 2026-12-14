/* Tabbie: "While you were away" (TB-HO-5).
 *
 * Workers run on the computer, not in the browser: closing the app or losing signal never stops them.
 * When this device comes back (page load, app back in front, network back) it asks the helper for the
 * chat's newest run and every update after this device's cursor (GET /run/replay, the request's
 * events.jsonl, ordered by seq). Missed updates show in one card above the composer, oldest first, with
 * their times, the run's pictures and any question waiting for you. While the chat is on screen the cursor
 * just follows along, so nothing seen live is replayed. The cursor is kept per device (localStorage).
 *
 * A run cut off by a restart: if it can resume its own session, cc-agents.js resumes it. If it can't
 * (a Codex run) and some actions may already have happened, nothing is resent blindly: the card lists what
 * finished, what is uncertain and what is safe to retry, with a Send again button.
 */
(function () {
  'use strict';
  if (window.__hxRunReplay) return;
  window.__hxRunReplay = true;

  const API = 'api/extensions/cc-agents/sidecar/';
  const KEY = 'hx-run-cursor:';
  const SEEN_RECOVERY = 'hx-run-recovery-seen:';
  const RECENT_MS = 30 * 60 * 1000;   // a finished run still replays this long after it ended
  const AWAY_MS = 8000;                // hidden at least this long counts as "away"
  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const sid = () => { try { return (typeof S !== 'undefined' && S.session && S.session.session_id) || null; } catch (_) { return null; } };
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) {} },
  };
  const cursorOf = (rid) => { const c = store.get(KEY + rid); return c && typeof c.seq === 'number' ? c.seq : null; };
  const cursorAge = (rid) => { const c = store.get(KEY + rid); return c && c.at ? Date.now() - c.at : Infinity; };
  const setCursor = (rid, seq) => { if (rid) store.set(KEY + rid, { seq, at: Date.now() }); };

  let card = null, shownFor = null, hiddenAt = 0, offline = false, busy = false;
  let lastRid = null;

  async function fetchReplay(s, rid, after) {
    const q = `session=${encodeURIComponent(s)}&after=${after || 0}` + (rid ? `&request=${encodeURIComponent(rid)}` : '');
    const r = await fetch(API + 'run/replay?' + q, { credentials: 'same-origin', cache: 'no-store' });
    if (!r.ok) throw new Error(String(r.status));
    return r.json();
  }

  const clock = (t) => { try { return new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }); } catch (_) { return ''; } };
  const stateLine = (d) => d.paused ? 'Paused' : ({ executing: 'Still working', planning: 'Still planning', done: 'Finished', failed: 'Interrupted', stopped: 'Stopped', awaiting_answer: 'Waiting for your answer', awaiting_answers: 'Waiting for your answer', awaiting_approval: 'Waiting for your approval' }[d.status] || d.status || '');

  function host() {
    const fly = document.querySelector('#composerWrap .composer-flyout');
    return fly || document.getElementById('composerWrap');
  }

  // The strip floats over the bottom of the chat: while it's up the chat gets that much more room at the
  // bottom (the live "Percolating…" line and the newest text sit above it, not under it).
  let lift = null;  // { ro, el, base }
  function unlift() {
    if (!lift) return;
    lift.ro.disconnect();
    const m = document.getElementById('messages');
    if (m) m.style.paddingBottom = lift.base;
    document.documentElement.classList.remove('hx-replay-on');
    lift = null;
  }
  function liftFor(c) {
    unlift();
    const m = document.getElementById('messages');
    const inner = c.querySelector('.hx-replay-inner') || c;
    if (!m || !window.ResizeObserver) return;
    const base = m.style.paddingBottom;
    const basePx = parseFloat(getComputedStyle(m).paddingBottom) || 0;
    const apply = () => {
      if (!c.isConnected) return unlift();
      const atEnd = m.scrollHeight - m.scrollTop - m.clientHeight < 80;
      const h = Math.ceil(inner.getBoundingClientRect().height) + 12;
      m.style.paddingBottom = (basePx + h) + 'px';
      if (atEnd) m.scrollTop = m.scrollHeight;
    };
    const ro = new ResizeObserver(apply);
    ro.observe(inner);
    lift = { ro, base };
    document.documentElement.classList.add('hx-replay-on');
    apply();
  }

  function close(advance) {
    if (card) { card.remove(); card = null; }
    unlift();
    if (advance && shownFor) setCursor(shownFor.rid, shownFor.seq);
    shownFor = null;
  }

  function show(d, mode) {
    const h = host();
    if (!h) return;
    close(false);
    card = document.createElement('section');
    card.className = 'hx-replay';
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', mode === 'recovery' ? 'Interrupted run' : 'Updates while you were away');
    const evs = d.events || [];
    const rec = d.recovery || {};
    let body = '';
    if (mode === 'recovery') {
      body = `<div class="hx-replay-head">${icon('InformationCircleIcon', 15)}<b>Interrupted by a restart</b></div>
        <p class="hx-replay-sub">Tabbie couldn't continue this run exactly where it stopped, so it was not sent again by itself.</p>
        <ul class="hx-replay-list is-recovery">${(rec.lines || []).map((l) => `<li>${esc(l)}</li>`).join('')}</ul>
        <div class="hx-replay-actions"><button type="button" class="hx-replay-btn is-primary" data-act="retry">Send again</button><button type="button" class="hx-replay-btn" data-act="close">Not now</button></div>`;
    } else {
      const n = evs.length;
      const extra = [];
      if (d.artifacts && d.artifacts.length) extra.push(`${d.artifacts.length} picture${d.artifacts.length === 1 ? '' : 's'} attached`);
      if (d.question) extra.push('a question is waiting for you');
      const live = /^(executing|planning)$/.test(d.status || '') && !d.paused;
      const latest = evs.length ? evs[evs.length - 1].text : '';
      const sub = [stateLine(d), extra.join(', ') || latest || d.prompt || ''].filter(Boolean).join(' · ');
      // one slim glass strip; tap it for the list of updates, × dismisses
      body = `<button type="button" class="hx-replay-head" data-act="toggle" aria-expanded="false">
          <span class="hx-replay-dot${live ? ' is-live' : ''}" aria-hidden="true"></span>
          <span class="hx-replay-txt"><b>${n} update${n === 1 ? '' : 's'} while you were away</b><span class="hx-replay-sub">${esc(sub)}</span></span>
          <span class="hx-replay-chev" aria-hidden="true">${icon('ArrowUp01Icon', 16)}</span>
        </button><button type="button" class="hx-replay-x" data-act="close" aria-label="Dismiss">${icon('Cancel01Icon', 14)}</button>
        <div class="hx-replay-more">${d.prompt ? `<p class="hx-replay-prompt">${esc(d.prompt)}</p>` : ''}
        <ol class="hx-replay-list">${evs.map((e) => `<li data-kind="${esc(e.kind)}"><time>${esc(clock(e.at))}</time><span class="hx-replay-t" title="${esc(e.text)}">${esc(e.text)}</span></li>`).join('')}</ol></div>`;
    }
    card.innerHTML = `<div class="hx-replay-inner${mode === 'recovery' ? ' is-recovery' : ''}">${body}</div>`;
    card.addEventListener('click', (e) => {
      const b = e.target.closest('[data-act]');
      if (!b) return;
      if (b.dataset.act === 'toggle') {
        const open = card.classList.toggle('is-open');
        b.setAttribute('aria-expanded', String(open));
        const l = card.querySelector('.hx-replay-list');
        if (open && l) l.scrollTop = l.scrollHeight;
        return;
      }
      if (b.dataset.act === 'retry') {
        store.set(SEEN_RECOVERY + d.request_id, 1);
        close(true);
        if (typeof window.cmdRetry === 'function') window.cmdRetry();
        return;
      }
      if (mode === 'recovery') store.set(SEEN_RECOVERY + d.request_id, 1);
      close(true);
    });
    shownFor = { rid: d.request_id, seq: d.last_seq, sid: sid() };
    h.appendChild(card);
    liftFor(card);
  }

  // reason: 'return' (this device was away: show what it missed) | 'live' (on screen: follow along)
  async function check(reason) {
    const s = sid();
    if (!s || busy || offline) return;
    busy = true;
    try {
      const first = await fetchReplay(s, null, 0).catch(() => null);  // the chat's newest run (cheap: capped)
      if (!first || !first.request_id || sid() !== s) { if (shownFor && shownFor.sid !== s) close(false); return; }
      const rid = first.request_id;
      if (shownFor && shownFor.sid !== s) close(false);
      const rec = first.recovery;
      if (rec && !rec.resumed_at && !rec.resumable && (rec.lines || []).length && !store.get(SEEN_RECOVERY + rid)) {
        if (!card || shownFor.rid !== rid) show(first, 'recovery');
        return;
      }
      const cur = cursorOf(rid);
      const running = first.status === 'executing' || first.status === 'planning' || first.paused || first.question
        || /^awaiting_/.test(first.status || '');  // still open: a question or plan waits for you
      const recent = first.updated && Date.now() - first.updated * 1000 < RECENT_MS;
      if (reason === 'live' && !card) { setCursor(rid, first.last_seq); lastRid = rid; return; }
      if (card) return;  // the card is open: it advances the cursor when dismissed
      const after = cur == null ? (running ? 0 : first.last_seq) : cur;  // a device that never saw a finished run: no backlog
      // nothing new, a finished run this device never followed, or a quick reload while watching it live
      if (first.last_seq <= after || !(running || (recent && cur != null)) || cursorAge(rid) < AWAY_MS) {
        setCursor(rid, first.last_seq); lastRid = rid; return;
      }
      const d = await fetchReplay(s, rid, after);
      if (sid() !== s || !d.events || !d.events.length) return;
      show(d, 'replay');
      lastRid = rid;
    } finally {
      busy = false;
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { hiddenAt = Date.now(); return; }
    if (hiddenAt && Date.now() - hiddenAt >= AWAY_MS) check('return');
    hiddenAt = 0;
  });
  window.addEventListener('offline', () => { offline = true; });
  window.addEventListener('online', () => { offline = false; check('return'); });
  window.addEventListener('pageshow', (e) => { if (e.persisted) check('return'); });

  // Chat switches and the first load: what this device missed in that chat. Then follow along.
  let sidSeen = null, tick = 0;
  setInterval(() => {
    const s = sid();
    if (s !== sidSeen) { sidSeen = s; close(false); if (s) check('return'); return; }
    if (s && !document.hidden && ++tick % 3 === 0) check('live');
  }, 1500);

  window.hxRunReplay = { check, close, show };
})();
