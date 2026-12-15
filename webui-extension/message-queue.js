/* Hermes — message queue you can see and push from (plain JS, no build step).
 *
 * Upstream already keeps a per-session client queue (ui.js SESSION_QUEUES + the #queueCard flyout)
 * and drains it one message per finished turn. But the default "busy" mode is steer, so a message
 * typed while a turn runs is injected straight into it and never shows up in a queue. This:
 *   1. Makes busy sends QUEUE when the user's mode is the default 'steer' (an explicit
 *      'queue' / 'interrupt' choice in Settings is left alone). Done by shadowing
 *      window._defaultMessageMode, the value upstream reads on the send path; the saved
 *      setting itself is untouched. /steer, /interrupt etc. still work as typed.
 *   2. Restyles upstream's queue card (header always shown, minimal rows) and adds a
 *      "Send now" action on each queued row: POST /api/chat/steer — the same endpoint
 *      upstream's steer uses — which pushes the text into the running turn. Edit-in-place,
 *      remove, reorder, combine and clear stay upstream's.
 *   3. ⌘/Ctrl+Enter in the composer while a turn runs = queue it and push it straight in.
 *      (No separate "Send now" button in the composer: the one send button queues.)
 *   4. While a Claude Code worker runs, queued messages go straight to it (it reads them at its next
 *      step) and Send now interrupts its current step first. Without a live worker (Codex, or the
 *      hub replying by itself) both fall back to the steer above. Each one Claude takes leaves a
 *      "Sent to Tabbie" bubble in the reply, where it was sent, kept through re-renders and reloads.
 *   4b. Ask / Steer / Pause / Cancel (TB-HO-5): a queued message first goes to the helper in "auto" mode.
 *      A status question ("how's it going?", "what's left?") is answered by Tabbie from the run's records,
 *      shown where you asked, and never reaches a worker (no pause, restart or extra context). "pause",
 *      "continue", "cancel" act on the run. Anything else is a steer for the named run, as before.
 *      "ask: …" / "steer: …" force either. Works for Codex runs too (asks, pause, cancel).
 *   5. Composer Enter fixes: no stray newline after Enter queues a message, and Enter on a
 *      slash command that is already typed in full sends it instead of only closing the menu.
 * Never drops a message: if the push is refused the item stays queued (it drains when the turn
 * ends, as upstream does), and if the turn already ended it is sent as a normal message. A toast
 * says which happened.
 */
(function () {
  'use strict';
  if (window.__hxMessageQueue) return;
  window.__hxMessageQueue = true;

  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  const has = (name) => { try { return typeof window[name] === 'function'; } catch (_) { return false; } };
  const st = () => (typeof S !== 'undefined' ? S : null);
  const curSid = () => { const s = st(); return (s && s.session && s.session.session_id) || null; };
  const toast = (m, ms, type) => { try { showToast(m, ms || 3200, type); } catch (_) {} };
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  const CHORD = isMac ? '⌘↵' : 'Ctrl+↵';
  const pushing = new Set(); // _queued_at stamps currently being pushed
  // Stamps already delivered (to Claude, into the reply, or sent as a turn). A saved copy of the queue
  // read before the delivery (upstream re-queues a rejected send, then reloads the chat) must never
  // bring one back, so the restore and the forwarder skip these and the card drops them.
  // Saved, so that holds after a reload too.
  const DELIVERED_KEY = 'hxq-delivered-v1';
  const delivered = new Set();
  try { JSON.parse(localStorage.getItem(DELIVERED_KEY) || '[]').forEach((ts) => delivered.add(ts)); } catch (_) {}
  const markDelivered = (ts) => {
    if (ts == null) return;
    delivered.add(ts);
    try { localStorage.setItem(DELIVERED_KEY, JSON.stringify([...delivered].slice(-200))); } catch (_) {}
  };
  // Out of the queue but not known to have arrived yet (ts -> {sid, entry}): the durable copy keeps these, so a
  // reload in that moment brings the message back instead of losing it.
  const inflight = new Map();

  // ── 1. queue instead of silent steer ───────────────────────────────────────
  let userMode = window._defaultMessageMode;
  try {
    Object.defineProperty(window, '_defaultMessageMode', {
      configurable: true,
      get() { return (userMode === 'queue' || userMode === 'interrupt') ? userMode : 'queue'; },
      set(v) { userMode = v; },
    });
  } catch (_) {}

  // ── queue helpers (upstream globals, reached by name) ──────────────────────
  const liveQueue = (sid) => { try { return _getSessionQueue(sid, false); } catch (_) { return []; } };
  function saveQueue(sid, q) {
    try {
      if (!q.length) { delete SESSION_QUEUES[sid]; _clearPersistedSessionQueue(sid); }
      else { SESSION_QUEUES[sid] = q; _persistSessionQueueStorage(sid, q); }
      delete _queueRenderKeys[sid];
    } catch (_) {}
    try { updateQueueBadge(sid); } catch (_) {}
  }
  function takeEntry(sid, ts) {
    const q = liveQueue(sid);
    const i = q.findIndex((e) => e && e._queued_at === ts);
    if (i === -1) return null;
    const entry = q.splice(i, 1)[0];
    saveQueue(sid, [...q]);
    return { entry, index: i };
  }
  function putBack(sid, entry, index) {
    try {
      const q = _getSessionQueue(sid, true);
      q.splice(Math.min(index, q.length), 0, entry);
      saveQueue(sid, [...q]);
    } catch (_) {}
  }
  const entryText = (e) => String((e && (e.text || e.message || e.content)) || '').trim();
  const realFiles = (e) => (e && Array.isArray(e.files) ? e.files.filter((f) => typeof Blob !== 'undefined' && f instanceof Blob) : []);
  const runningFor = (sid) => { const s = st(); return !!(s && s.busy && s.activeStreamId && curSid() === sid); };

  // Send a (removed) entry as a normal turn, the way upstream's drain does.
  function sendAsTurn(entry) {
    const s = st(), msg = document.getElementById('msg');
    if (!s || !msg || !has('send') || msg.value.trim() || (s.pendingFiles && s.pendingFiles.length)) return false;
    msg.value = entryText(entry);
    s.pendingFiles = realFiles(entry);
    try { autoResize(); renderTray(); } catch (_) {}
    send({ goalContinuationId: entry.goal_continuation_id || '' });
    return true;
  }

  // ── 2a. straight to the running Claude Code worker ────────────────────────
  // While the hub waits on a Claude Code worker, steering the hub only lands when the worker is done.
  // The helper writes the message into the worker's own input instead (providers.LiveInput):
  // "queue" = Claude reads it at its next step; "now" = it stops the current step and reads it.
  const SIDE = 'api/extensions/cc-agents/sidecar/worker';
  async function sideJSON(url, body) {
    const r = await fetch(url, body ? { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : { credentials: 'same-origin', cache: 'no-store' });
    if (!r.ok) throw new Error(String(r.status));
    return r.json();
  }
  let liveCache = { sid: null, at: 0, open: false, reason: '' };
  async function workerOpen(sid) {
    if (liveCache.sid === sid && Date.now() - liveCache.at < 4000) return liveCache.open;
    let open = false, reason = '';
    try { const d = await sideJSON(`${SIDE}?session=${encodeURIComponent(sid)}`); open = !!d.open; reason = d.reason || ''; } catch (_) { reason = 'helper'; }
    liveCache = { sid, at: Date.now(), open, reason };
    return open;
  }
  // false = no live worker: use the old path. Otherwise an object: kind 'steer' = the helper has it on record
  // for the worker (from here syncSent follows it, and puts it back in the queue if the run ends unread);
  // ask | pause | resume | cancel = Tabbie handled it itself (mode 'auto').
  // cid names the queued entry, so sending it again after a reload never delivers it twice.
  async function toWorker(sid, text, mode, ts, anchor, files) {
    let res;
    try { res = await sideJSON(`${SIDE}/message`, { session: sid, text, mode, cid: String(ts), anchor, files }); } catch (_) { return false; }
    return res && res.ok !== undefined && res.kind !== 'none' && (res.ok || res.kind !== 'steer') ? res : false;
  }
  // The hint/toast wording: a live worker will take text-only queued messages within seconds.
  const workerTakes = (sid) => liveCache.sid === sid && liveCache.open;

  // ── 2b. messages sent mid-reply ("Sent to Tabbie") ─────────────────────────
  // While it's on its way it's a small "Sending to Tabbie" chip at the end of the reply. Once the worker has it,
  // the reply so far ends there: it folds into a short summary (the worker's own "So far:" line, which
  // providers.LiveInput asks for), your message follows as a normal bubble, and the reply carries on under it. The reply's DOM is rebuilt often (stream rewinds, re-renders,
  // settling), so a note remembers the text it followed and is put back after it; when that text is gone
  // (the settled reply kept only its answer) it sits under the message that started the turn.
  // The words live in a shadow root: upstream reads the reply's textContent while streaming, and must not see
  // them. The helper keeps the record (syncSent), so reloads, restarts and your other devices show the same
  // ones; a copy on this device shows them at once and keeps the ones the helper never saw (asks, Codex).
  const NOTES_KEY = 'hxq-sent-v1';
  const notes = new Map(); // sid -> [{ el, id, rid, state, idx, raw, key, at, text, label, kind, t }]
  const FIELDS = ['id', 'rid', 'state', 'idx', 'raw', 'key', 'at', 'text', 'files', 'label', 'kind', 't'];
  const RAW = 300; // enough of the turn's message to know it again
  const norm = (t) => String(t || '').replace(/\s+/g, ' ').trim();
  const userRows = (inner) => Array.from(inner.querySelectorAll('.msg-row[data-role="user"]'));
  function saveNotes(sid) {
    try {
      const all = JSON.parse(localStorage.getItem(NOTES_KEY) || '{}');
      delete all[sid]; // re-added last: the oldest chats fall off first
      all[sid] = (notes.get(sid) || []).filter((n) => !n.tmp).map((n) => Object.fromEntries(FIELDS.map((f) => [f, n[f]])));
      const keep = Object.keys(all).slice(-30);
      localStorage.setItem(NOTES_KEY, JSON.stringify(Object.fromEntries(keep.map((k) => [k, all[k]]))));
    } catch (_) {}
  }
  (function loadNotes() {
    try {
      for (const [sid, list] of Object.entries(JSON.parse(localStorage.getItem(NOTES_KEY) || '{}'))) {
        notes.set(sid, list.map((n) => ({ ...n, sid, el: noteEl({ ...n, sid }) })));
      }
    } catch (_) {}
  })();
  function noteEl(n) {
    const el = document.createElement('div');
    el.className = 'hxq-sent' + (n.kind ? ' is-' + n.kind : '');
    el.setAttribute('role', 'note');
    const root = el.attachShadow({ mode: 'open' });
    root.innerHTML = '<style>[part=body]{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:6;overflow:hidden;white-space:pre-wrap;overflow-wrap:anywhere}'
      + '.open [part=body]{display:block}[hidden]{display:none!important}:host(.is-waiting) :is([part=body],.open [part=body]){display:block;white-space:nowrap;text-overflow:ellipsis}</style>'
      + '<div part="files" hidden></div><div part="bubble"><div part="body"></div><button part="more" type="button" aria-expanded="false" hidden>Show more</button></div><div part="label"><i part="dot"></i><span></span></div>';
    const box = root.querySelector('[part=bubble]'), body = root.querySelector('[part=body]'), more = root.querySelector('[part=more]');
    body.textContent = n.text;
    box.hidden = !n.text;
    if (n.files && n.files.length) {
      const fs = root.querySelector('[part=files]');
      fs.hidden = false;
      for (const f of n.files) {
        const name = String(f.name || f.path || '').split('/').pop();
        const url = `api/file/raw?session_id=${encodeURIComponent(n.sid || '')}&path=${encodeURIComponent(name)}`; // as upstream's own user messages
        const a = document.createElement('a');
        a.href = url; a.target = '_blank'; a.rel = 'noopener'; a.title = name;
        if (/\.(png|jpe?g|gif|webp|avif|heic)$/i.test(name)) {
          a.setAttribute('part', 'image');
          const img = document.createElement('img');
          img.setAttribute('part', 'img'); img.alt = name; img.src = url;
          a.append(img);
        } else { a.setAttribute('part', 'file'); a.textContent = name; }
        fs.append(a);
      }
    }
    paintLabel(n, el);
    more.addEventListener('click', (e) => {
      e.stopPropagation();
      const on = box.classList.toggle('open');
      more.textContent = on ? 'Show less' : 'Show more';
      more.setAttribute('aria-expanded', String(on));
    });
    if (typeof ResizeObserver === 'function') {
      new ResizeObserver(() => { if (!box.classList.contains('open')) more.hidden = body.scrollHeight <= body.clientHeight + 2; }).observe(body);
    }
    return el;
  }
  function paintLabel(n, el) {
    const label = n.state === 'waiting' ? 'Sending to Tabbie' : n.label;
    el.classList.toggle('is-waiting', n.state === 'waiting');
    const time = n.t ? new Date(n.t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
    el.setAttribute('aria-label', `${label}: ${n.text}`);
    el.shadowRoot.querySelector('[part=label] span').textContent = label + (time && n.state !== 'waiting' ? ` · ${time}` : '');
  }
  // The visible paragraphs, lists and code blocks of the reply (or replies) after a user row, in order.
  function replyBlocks(row) {
    const out = [];
    for (let el = row.nextElementSibling; el && !el.matches('.msg-row[data-role="user"]'); el = el.nextElementSibling) {
      for (const body of el.querySelectorAll('.assistant-segment > .msg-body')) {
        if (!body.getClientRects().length) continue;
        for (const b of body.children) if (!b.matches('.hxq-sent, .hxq-sum') && norm(b.textContent)) out.push(b);
      }
    }
    return out;
  }
  function anchorOf(n, row, blocks) {
    if (n.state === 'waiting') return blocks[blocks.length - 1] || row; // on its way: keeps to the end
    if (!n.key) return row;
    let best = null;
    blocks.forEach((b, i) => {
      if (norm(b.textContent).includes(n.key) && (!best || Math.abs(i - n.at) < Math.abs(best.i - n.at))) best = { b, i };
    });
    return best ? best.b : row;
  }
  const rowTime = (row) => {
    const el = row.matches('[data-message-anchor-key]') ? row : row.querySelector('[data-message-anchor-key^="user|"]');
    const m = /^user\|([\d.]+)/.exec((el && el.getAttribute('data-message-anchor-key')) || '');
    return m ? parseFloat(m[1]) * 1000 : 0;
  };
  // The message that started the turn: by its text, else (sent before that was recorded) by time.
  function rowOf(n, rows) {
    if (n.raw) {
      const same = rows.filter((r) => String(r.dataset.rawText || '').slice(0, RAW) === n.raw);
      return same.find((r) => n.idx != null && r.dataset.sessionMsgIdx === n.idx) || same.filter((r) => rowTime(r) <= n.t).pop() || null;
    }
    return rows.filter((r) => rowTime(r) && rowTime(r) <= n.t).pop() || null;
  }
  function placeNotes() {
    const inner = document.getElementById('msgInner');
    if (!inner || !notes.size) return;
    const list = notes.get(curSid()) || [];
    const mine = new Set(list.map((n) => n.el));
    inner.querySelectorAll('.hxq-sent').forEach((n) => { if (!mine.has(n)) n.remove(); }); // HTML-cache copies, other chats
    // Settled in their place already (the usual case on every streamed word): nothing to measure.
    const fresh = runningFor(curSid()) && list.some((n) => n.id && Date.now() - n.t < 180000); // its "So far:" line may still be coming
    if ((!fresh || Date.now() - lastPlaced < 400) && list.every((n) => n.ok && n.state !== 'waiting' && n.el.isConnected && n.prev && n.el.previousElementSibling === n.prev)) return;
    const rows = list.length ? userRows(inner) : [];
    lastPlaced = Date.now();
    const sums = new Set(), cut = new Map(); // summaries in use; row -> first block not yet behind a message
    const last = new Map(), blocksOf = new Map(); // anchor -> its last note; row -> its reply's blocks
    for (const n of list) {
      const row = rowOf(n, rows);
      if (!row) { n.el.remove(); n.ok = false; continue; } // turn not rendered (windowed out, or edited away)
      if (!blocksOf.has(row)) blocksOf.set(row, replyBlocks(row));
      const a = anchorOf(n, row, blocksOf.get(row));
      const prev = last.get(a) || a;
      if (prev.nextElementSibling !== n.el) prev.after(n.el); // no-op once placed: no observer loop
      n.prev = prev; n.ok = !n.key || a !== row;
      last.set(a, n.el);
      if (a !== row && n.state === 'delivered') { foldBefore(n, blocksOf.get(row), cut.get(row) || 0, sums); cut.set(row, blocksOf.get(row).indexOf(a) + 1); }
    }
    inner.querySelectorAll('.hxq-sum').forEach((s) => { if (!sums.has(s)) s.remove(); });
  }
  // The reply between the last message and this one, folded to what it came to. Tap it to read it all.
  const SO_FAR = /^so far\s*[:,]\s*/i;
  function foldBefore(n, blocks, from, sums) {
    const to = blocks.indexOf(n.prev.matches('.hxq-sent') ? anchorPrev(n) : n.prev);
    const part = blocks.slice(from, to + 1).filter((b) => !SO_FAR.test(norm(b.textContent)));
    if (!part.length) return;
    const line = blocks.slice(to + 1, to + 4).find((b) => SO_FAR.test(norm(b.textContent)));
    const said = norm((line || part[part.length - 1]).textContent).replace(SO_FAR, '').replace(/^\p{Ll}/u, (c) => c.toUpperCase());
    if (!line && part.length < 3 && part.reduce((t, b) => t + b.textContent.length, 0) < 300) return; // short already
    if (line) line.toggleAttribute('data-hxq-fold', true); // it's the summary's text now
    if (!n.sum) {
      n.sum = document.createElement('div');
      n.sum.className = 'hxq-sum';
      const root = n.sum.attachShadow({ mode: 'open' });
      root.innerHTML = '<button part="sum" type="button"><span part="sum-head"></span><span part="sum-text"></span></button>';
      root.firstChild.addEventListener('click', () => { n.open = !n.open; n.ok = false; placeNotes(); });
    }
    part.forEach((b) => b.toggleAttribute('data-hxq-fold', !n.open));
    const [btn, head, text] = ['sum', 'sum-head', 'sum-text'].map((p) => n.sum.shadowRoot.querySelector(`[part="${p}"]`));
    const h = `So far · ${part.length} update${part.length === 1 ? '' : 's'} · ${n.open ? 'Hide' : 'Show'}`;
    if (head.textContent !== h) head.textContent = h;
    const short = said.length > 280 ? said.slice(0, 279).replace(/\s+\S*$/, '') + '…' : said;
    if (text.textContent !== short) text.textContent = short;
    btn.setAttribute('aria-expanded', String(!!n.open));
    if (part[0].previousElementSibling !== n.sum) part[0].before(n.sum);
    sums.add(n.sum);
  }
  const anchorPrev = (n) => { let p = n.prev; while (p && p.matches('.hxq-sent')) p = p.previousElementSibling; return p; };
  let observed = null, placing = 0, lastPlaced = 0;
  const placeSoon = () => { if (!placing) placing = requestAnimationFrame(() => { placing = 0; placeNotes(); }); };
  const observer = typeof MutationObserver === 'function' ? new MutationObserver(placeSoon) : null;
  function watchTranscript() {
    const inner = document.getElementById('msgInner');
    if (observed && inner === observed && (notes.get(curSid()) || []).length) placeSoon();
    if (!observer || !inner || inner === observed) return;
    observer.disconnect();
    observer.observe(inner, { childList: true, subtree: true });
    observed = inner;
    placeSoon();
  }
  // Where the reply is now: the turn's message and the last text written.
  function hereNow(sid) {
    const inner = curSid() === sid && document.getElementById('msgInner');
    const row = inner && userRows(inner).pop();
    if (!row) return {};
    const blocks = replyBlocks(row), tail = blocks[blocks.length - 1];
    return { idx: row.dataset.sessionMsgIdx, raw: String(row.dataset.rawText || '').slice(0, RAW), key: tail ? norm(tail.textContent).slice(-80) : '', at: blocks.length - 1 };
  }
  function noteSent(sid, text, label, kind, more) {
    const n = { ...hereNow(sid), text: text.slice(0, 8000), label: label || 'Sent to Tabbie', kind: kind || '', t: Date.now(), ...more, sid };
    if (n.id && (notes.get(sid) || []).some((x) => x.id === n.id)) return;
    n.el = noteEl(n);
    notes.set(sid, [...(notes.get(sid) || []), n].slice(-60));
    saveNotes(sid);
    watchTranscript();
    placeNotes();
    if (n.tmp || !(notes.get(sid) || []).some((x) => x.tmp)) { // taking over from its own chip: no second entrance
      n.el.classList.add('is-new');
      setTimeout(() => n.el.classList.remove('is-new'), 600);
    }
    try { scrollIfPinned(); } catch (_) {}
    return n;
  }

  // The helper's record of what was sent into this chat's runs: adds the ones this page doesn't have (after a
  // reload, a restart, or sent from another device), and turns "Sending" into "Sent" once the worker has it.
  // One the run ended without reading goes back in the queue, where you can see, edit or send it.
  const synced = new Map(); // sid -> when
  let syncing = false;
  async function syncSent(sid) {
    if (!sid || syncing) return;
    const list0 = notes.get(sid) || [];
    const every = list0.some((n) => n.state === 'waiting') ? 2000 : runningFor(sid) ? 6000 : 60000;
    if (Date.now() - (synced.get(sid) || 0) < every) return;
    syncing = true; synced.set(sid, Date.now());
    try {
      const rows = (await sideJSON(`${SIDE}/messages?session=${encodeURIComponent(sid)}`)).messages || [];
      let list = notes.get(sid) || [], changed = false, pop = null;
      for (const m of rows) {
        const ts = m.cid ? Number(m.cid) : null;
        if (ts && !delivered.has(ts)) markDelivered(ts); // a copy still in this page's queue is dropped below
        let n = list.find((x) => x.id === m.id);
        if (m.state === 'missed') {
          const r = await sideJSON(`${SIDE}/requeue`, { session: sid, request: m.request_id, id: m.id });
          if (r.ok) requeue(sid, r);
          if (n) { n.el.remove(); list = list.filter((x) => x !== n); changed = true; }
          continue;
        }
        if (n && n.state === m.state) continue;
        changed = true;
        if (n) {
          // it just got read: the reply so far ends here, whatever was written while it was on its way
          if (m.state === 'delivered' && m.read_at && Date.now() / 1000 - m.read_at < 15 && runningFor(sid)) {
            Object.assign(n, hereNow(sid)); n.ok = false; pop = n.el;
          }
          n.state = m.state; paintLabel(n, n.el); continue;
        }
        const a = m.anchor || {};
        n = { id: m.id, rid: m.request_id, state: m.state, raw: a.raw || '', key: a.key || '', at: a.at, sid, files: m.files, text: m.show !== undefined ? m.show : m.text, label: 'Sent to Tabbie', kind: '', t: m.at * 1000 };
        n.el = noteEl(n);
        list = [...list, n];
      }
      // gone from the record while still unread: another device took it back into its queue
      const ids = new Set(rows.map((m) => m.id));
      const gone = list.filter((n) => n.state === 'waiting' && n.id && !ids.has(n.id));
      if (gone.length) { gone.forEach((n) => n.el.remove()); list = list.filter((n) => !gone.includes(n)); changed = true; }
      dropDelivered(sid);
      if (changed) { notes.set(sid, list.sort((a, b) => a.t - b.t).slice(-60)); saveNotes(sid); placeNotes(); }
      if (pop) { pop.classList.add('is-new'); setTimeout(() => pop.classList.remove('is-new'), 600); try { scrollIfPinned(); } catch (_) {} }
    } catch (_) {} finally { syncing = false; } // helper down: what this device saved stays on screen
  }
  const unread = new Set(); // put back because the run ended first (for the hint)
  function requeue(sid, m) {
    try {
      const ts = Date.now(), q = _getSessionQueue(sid, true), e = { text: m.text, files: [], _queued_at: ts };
      if (m.files && m.files.length) { e._up = m.files; refill(sid, e); }
      q.push(e);
      liveSeen.add(sid); unread.add(ts); hold(ts);
      saveQueue(sid, [...q]);
    } catch (_) {}
    toast('The reply ended before it read your message, so it’s back in the queue', 4500);
  }

  // What Tabbie did with a message it handled itself (not a steer). Plain text: ** and _ marks dropped.
  const plain = (t) => String(t || '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/(^|\s)_(.+?)_(?=\s|$)/g, '$1$2');
  function handled(sid, text, res) {
    const k = res.kind;
    if (k === 'ask') {
      if (curSid() === sid) noteSent(sid, `“${text}”\n${plain(res.answer)}`, 'Asked Tabbie · workers kept running', 'ask');
      return;
    }
    const msg = {
      pause: res.state === 'pausing' ? 'Pausing at the next safe point (no model call is cut off)' : res.ok ? 'Paused. Say "continue" or tap Resume to carry on' : 'Nothing is running to pause',
      resume: res.ok ? 'Resumed where it stopped' : 'Nothing is paused',
      cancel: res.ok ? 'Stopped. Work so far stays' : 'Nothing is running to stop',
    }[k] || '';
    if (curSid() === sid && res.ok) noteSent(sid, msg, { pause: 'Pause', resume: 'Resume', cancel: 'Cancel' }[k], k);
    toast(msg, 3200);
  }

  // ── 2. push one queued entry straight into the running turn ───────────────
  // mode: 'queue' (next step), 'now' (interrupt: always a steer), 'ask-only' (no live Claude worker:
  // Tabbie answers Ask / Pause / Cancel itself, anything else stays queued for after the reply).
  // A queued file is only in this page's memory: upload it as soon as it's queued, so the worker can open it
  // and a reload can bring it back (refill).
  async function upload(sid, e) {
    if (e._up) return e._up;
    if (!e.__upl) {
      Object.defineProperty(e, '__upl', { configurable: true, enumerable: false, value: uploadPendingFiles({ clearPending: false, sessionId: sid, files: realFiles(e) })
        .then((up) => { if (up && up.length === realFiles(e).length) e._up = up.map((u) => ({ name: u.name, path: u.path })); })
        .catch(() => {}).finally(() => { delete e.__upl; }) });
    }
    await e.__upl;
    return e._up;
  }
  async function refill(sid, e) {
    const ts = e._queued_at;
    pushing.add(ts);
    try {
      e.files = await Promise.all(e._up.map(async (u) => {
        const name = String(u.name || u.path).split('/').pop();
        const r = await fetch(`api/file/raw?session_id=${encodeURIComponent(sid)}&path=${encodeURIComponent(name)}`, { credentials: 'same-origin' });
        if (!r.ok) throw new Error(String(r.status));
        const b = await r.blob();
        return new File([b], name, { type: b.type });
      }));
    } catch (_) { toast('Couldn’t bring back a queued message’s attachment: add it again before it sends', 5000, 'warning'); }
    pushing.delete(ts);
    try { delete _queueRenderKeys[sid]; updateQueueBadge(sid); } catch (_) {}
  }
  async function pushNow(sid, ts, mode) {
    if (!sid || ts == null || pushing.has(ts)) return;
    const held = liveQueue(sid).find((e) => e && e._queued_at === ts);
    if (held) inflight.set(ts, { sid, entry: held });
    const chip = held ? sendingChip(sid, held) : null;
    try { await push(sid, ts, mode); } finally { if (chip) chip(); inflight.delete(ts); mirrorWrite(sid, liveQueue(sid)); }
  }
  // It has left the queue card and the helper hasn't confirmed it yet (a slow line, an upload): show it on its way
  // meanwhile, so it's never nowhere. Not saved: the real note, or the queue, takes over.
  function sendingChip(sid, entry) {
    if (!runningFor(sid)) return null;
    const text = entryText(entry) || realFiles(entry).map((f) => f.name).join(', ');
    const n = noteSent(sid, text, '', '', { tmp: true, state: 'waiting' });
    return () => {
      n.el.remove();
      notes.set(sid, (notes.get(sid) || []).filter((x) => x !== n));
      placeNotes();
    };
  }
  async function push(sid, ts, mode) {
    const taken = takeEntry(sid, ts); // out of the queue first so a drain can't also send it
    if (!taken) return;
    const { entry, index } = taken;
    const text0 = entryText(entry);
    if (runningFor(sid)) liveCache.at = 0;  // fresh state (and the reason for the toast)
    const hasFiles = realFiles(entry).length > 0;
    if ((text0 || hasFiles) && runningFor(sid) && mode !== 'now' && !(hasFiles && mode === 'ask-only')) {
      pushing.add(ts);
      const live = await workerOpen(sid);
      if (hasFiles && live) await upload(sid, entry);
      const here = hereNow(sid);
      const res = hasFiles && !(live && entry._up) ? false : await toWorker(sid, text0, hasFiles ? 'queue' : 'auto', ts, here, entry._up);
      pushing.delete(ts);
      if (res && res.kind !== 'steer') { markDelivered(ts); handled(sid, text0, res); return; }
      if (res) {
        markDelivered(ts);
        noteSent(sid, text0, '', '', { ...here, id: res.id, rid: res.request_id, state: 'waiting', files: entry._up });
        return;
      }
      if (mode === 'ask-only' || live) { putBack(sid, entry, index); if (live) liveCache.at = 0; return; }
    } else if (mode === 'ask-only') { putBack(sid, entry, index); return; }
    if ((text0 || hasFiles) && runningFor(sid) && mode === 'now' && await workerOpen(sid) && (!hasFiles || await upload(sid, entry))) {
      pushing.add(ts);
      const here = hereNow(sid);
      const res = await toWorker(sid, text0, 'now', ts, here, entry._up);
      pushing.delete(ts);
      if (res) {
        markDelivered(ts);
        noteSent(sid, text0, '', '', { ...here, id: res.id, rid: res.request_id, state: 'waiting', files: entry._up });
        toast('Sent to Tabbie: it stopped its step to read it now', 2600);
        return;
      }
      liveCache.at = 0;
    }

    if (!runningFor(sid)) {
      // Nothing running to push into: just send it now as a normal message.
      if (curSid() === sid && !(st() && st().busy) && sendAsTurn(entry)) { markDelivered(ts); return; }
      putBack(sid, entry, index);
      toast('Nothing running to push into, so it stays queued', 3200);
      return;
    }

    pushing.add(ts);
    let res = null;
    try {
      let text = text0;
      const files = realFiles(entry);
      if (files.length && has('_steerTextWithPendingFiles')) text = await _steerTextWithPendingFiles(text0, sid, files);
      if (!text) throw Object.assign(new Error('empty'), { status: 400 });
      res = await api('/api/chat/steer', { method: 'POST', retries: 0, body: JSON.stringify({ session_id: sid, text }) });
      if (res && res.accepted) {
        markDelivered(ts);
        try { const acc = _steerAcceptedBySid.get(sid) || []; acc.push(text); _steerAcceptedBySid.set(sid, acc); } catch (_) {}
        if (curSid() === sid) noteSent(sid, text0 || text);
        const why = { codex: 'Codex can’t take messages mid-run, so Tabbie reads it when Codex finishes',
          older: 'This run started before the update, so it’s read when the run ends. New runs take messages straight away',
          helper: 'Couldn’t reach Tabbie’s helper, so it’s read when this step ends' }[liveCache.sid === sid ? liveCache.reason : ''];
        toast(why || 'Sent into the current reply', why ? 5000 : 2200);
        return;
      }
    } catch (e) {
      res = { accepted: false, fallback: 'network_error', uncertain: !(e && e.status) };
    } finally {
      pushing.delete(ts);
    }

    // Not delivered (or unknown): never drop it.
    const fb = res && res.fallback;
    if (fb === 'gateway_steer_uncertain' || (res && res.uncertain)) {
      putBack(sid, entry, index);
      toast('Couldn’t confirm it reached the agent, so it stays queued. Remove it if the reply picks it up.', 5000, 'warning');
      return;
    }
    if (!runningFor(sid) && curSid() === sid && !(st() && st().busy) && sendAsTurn(entry)) {
      markDelivered(ts);
      toast('The reply had finished, so it was sent as a new message', 3200);
      return;
    }
    putBack(sid, entry, index);
    let why = '';
    try { why = t(_steerFailureMessageKey(fb)); } catch (_) {}
    toast((why ? why + '. ' : 'Couldn’t push it in. ') + (workerTakes(sid) ? 'It stays queued and goes to Tabbie in a moment.' : 'It stays queued and sends after this reply.'), 4500, 'warning');
  }
  window.hxQueuePushNow = pushNow;

  // Upstream drains a queued message by writing it into the composer and sending it, which wiped
  // whatever the user was typing. Keep that draft (and its files) and put it back after the send.
  let draft = null;
  function keepDrafts() {
    const shift = window.shiftQueuedSessionMessage, send0 = window.send;
    if (typeof shift !== 'function' || typeof send0 !== 'function' || shift.__hxDraft) return;
    const wrappedShift = function (sid) {
      const first = liveQueue(sid)[0];
      if (first && held.has(first._queued_at)) return null; // brought back while nothing ran: you send it, it never goes by itself
      const next = shift.apply(this, arguments);
      const box = document.getElementById('msg'), s = st();
      const files = (s && s.pendingFiles) || [];
      if (next && box && (box.value.trim() || files.length)) draft = { text: box.value, files: [...files], at: Date.now() };
      return next;
    };
    wrappedShift.__hxDraft = true;
    window.shiftQueuedSessionMessage = wrappedShift;
    window.send = function () {
      const d = draft && Date.now() - draft.at < 5000 ? draft : null;
      draft = null;
      const out = send0.apply(this, arguments);
      if (d) {
        const restore = () => {
          const box = document.getElementById('msg'), s = st();
          if (!box || box.value.trim()) return;  // the send didn't go out (upstream kept it) or the user typed again
          box.value = d.text;
          if (s) s.pendingFiles = d.files;
          try { autoResize(); renderTray(); } catch (_) {}
        };
        setTimeout(restore, 250);
        Promise.resolve(out).finally(() => setTimeout(restore, 0));
      }
      return out;
    };
  }
  keepDrafts();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', keepDrafts);
  window.addEventListener('load', keepDrafts);

  // ── 2c. queued messages survive a reload ──────────────────────────────────
  // The queue is persisted ('hermes-queue-<sid>') but upstream never rebuilds it on load: it only puts
  // the first entry in an empty composer, and only if it's newer than the last assistant reply, which
  // a run that finished after the reload always is. Otherwise the entry sat orphaned in storage.
  // Snapshot it (at start-up, and before each loadSession, since upstream may clear it), then put it
  // back in the in-memory queue once that chat's messages are loaded; the forwarder / drain take over.
  const persisted = new Map(); // sid -> entries read from storage, not yet restored
  const held = new Set(); // brought back with no run going: upstream drains on any "not busy" (even the page load itself)
  const hold = (ts) => { const s = st(); if (!(s && s.busy)) held.add(ts); };
  const restoredTs = new Set(); // _queued_at of entries brought back (for the idle hint)
  const PREFIX = 'hermes-queue-';
  function snapshot(sid) {
    const read = (store) => {
      try {
        for (let i = 0; i < store.length; i++) {
          const k = store.key(i);
          if (!k || !k.startsWith(PREFIX) || (sid && k !== PREFIX + sid)) continue;
          const v = JSON.parse(store.getItem(k) || '[]');
          if (Array.isArray(v) && v.length && !persisted.has(k.slice(PREFIX.length))) persisted.set(k.slice(PREFIX.length), v);
        }
      } catch (_) {}
    };
    read(window.sessionStorage); read(window.localStorage); // sessionStorage wins, as upstream reads it
  }
  // A durable copy upstream never touches ('tabbie-queue-<sid>'): upstream's own restore clears its copy as it
  // loads the chat after a reload (often before this file runs), so a queued message vanished. The copy follows
  // every change to a queue this page has held; a clear only counts once that queue was live here (so the
  // restore-time clear can't wipe it), and entries already sent are filtered out when it comes back.
  const MIRROR = 'tabbie-queue-';
  const liveSeen = new Set();
  const mirrorWrite = (sid, q) => {
    try {
      const out = [...inflight.values()].filter((x) => x.sid === sid && !delivered.has(x.entry._queued_at)).map((x) => x.entry);
      const keep = out.filter((e) => !(q || []).includes(e)).concat(q || []).filter((e) => e && (entryText(e) || e._up)).map((e) => Object.assign({}, e, { files: [] }));
      if (keep.length) localStorage.setItem(MIRROR + sid, JSON.stringify(keep)); else localStorage.removeItem(MIRROR + sid);
    } catch (_) {}
  };
  function hookMirror() {
    const p = window._persistSessionQueueStorage, c = window._clearPersistedSessionQueue;
    if (typeof p !== 'function' || typeof c !== 'function' || p.__hxMirror) return;
    const wp = function (sid, queue) {
      const r = p.apply(this, arguments);
      if (sid) { if (Array.isArray(queue) && queue.length) liveSeen.add(sid); if (liveSeen.has(sid)) mirrorWrite(sid, queue); }
      return r;
    };
    const wc = function (sid) {
      const r = c.apply(this, arguments);
      if (sid && liveSeen.has(sid) && !liveQueue(sid).length) mirrorWrite(sid, []);
      return r;
    };
    wp.__hxMirror = wc.__hxMirror = true;
    window._persistSessionQueueStorage = wp;
    window._clearPersistedSessionQueue = wc;
  }
  hookMirror();
  function snapshotMirror(sid) {
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (!k || !k.startsWith(MIRROR) || (sid && k !== MIRROR + sid)) continue;
        const id = k.slice(MIRROR.length);
        const v = JSON.parse(localStorage.getItem(k) || '[]');
        if (!Array.isArray(v) || !v.length) continue;
        const have = persisted.get(id) || [];
        const ts = new Set(have.map((e) => e && e._queued_at));
        const merged = have.concat(v.filter((e) => e && !ts.has(e._queued_at)));
        if (merged.length) persisted.set(id, merged);
      }
    } catch (_) {}
  }
  snapshot(null);
  snapshotMirror(null);
  const msgText = (m) => {
    const c = m && m.content;
    if (typeof c === 'string') return c;
    return Array.isArray(c) ? c.map((p) => (p && (p.text || (typeof p === 'string' ? p : ''))) || '').join('\n') : '';
  };
  // Sent for real = its text is a user message from after it was queued (timestamps are seconds).
  function alreadySent(e, msgs) {
    const text = entryText(e);
    return msgs.some((m) => {
      if (!m || m.role !== 'user') return false;
      const ts = (m.timestamp || m._ts || 0) * 1000;
      if (ts && e._queued_at && ts < e._queued_at - 1000) return false;
      const body = msgText(m).trim();
      if (!text) return !!(e._up && (m.attachments || []).length);
      return body === text || (text.length > 8 && body.includes(text));
    });
  }
  function tryRestore(sid) {
    const pending = sid && persisted.get(sid);
    if (!pending) return;
    try { if (_loadingSessionId === sid) return; } catch (_) {} // messages not in yet
    const s = st();
    if (!s || curSid() !== sid || !Array.isArray(s.messages)) return;
    persisted.delete(sid);
    const q = liveQueue(sid);
    const have = new Set(q.map((e) => e && e._queued_at));
    const back = pending.filter((e) => e && (entryText(e) || e._up) && !have.has(e._queued_at) && !delivered.has(e._queued_at)
      && !alreadySent(e, s.messages));
    if (!back.length) { if (!q.length) mirrorWrite(sid, []); return; }
    // Upstream may have put the first one in the composer as a draft: it's queued again, so clear it.
    const box = document.getElementById('msg');
    if (box && back.some((e) => entryText(e) === box.value.trim())) {
      const text = box.value;
      box.value = '';
      try { _clearRestoredGoalContinuationDraft(); } catch (_) {}
      try { _clearComposerDraft(sid, text, []); } catch (_) {}
      try { autoResize(); } catch (_) {}
    }
    try {
      const live = _getSessionQueue(sid, true);
      back.forEach((e) => {
        const c = Object.assign({}, e, { files: realFiles(e) });
        live.push(c); restoredTs.add(e._queued_at); hold(e._queued_at);
        if (c._up && !c.files.length) refill(sid, c);
      }); // stored Files are {} by now
      live.sort((a, b) => (a._queued_at || 0) - (b._queued_at || 0));
      liveSeen.add(sid);
      _persistSessionQueueStorage(sid, live);
      delete _queueRenderKeys[sid];
    } catch (_) { return; }
    try { updateQueueBadge(sid); } catch (_) {}
    const n = back.length === 1 ? 'Your queued message is' : `${back.length} queued messages are`;
    toast(runningFor(sid) ? `${n} still queued` : `${n} still queued: use Send now to send`, 4000);
  }
  function hookLoadSession() {
    const orig = window.loadSession;
    if (typeof orig !== 'function' || orig.__hxqRestore) return false;
    const w = async function (sid) {
      if (sid) { snapshot(String(sid)); snapshotMirror(String(sid)); }
      try { return await orig.apply(this, arguments); } finally { tryRestore(curSid()); synced.delete(curSid()); syncSent(curSid()); }
    };
    w.__hxqRestore = true;
    window.loadSession = w;
    return true;
  }

  function dropDelivered(sid) {
    const q = sid ? liveQueue(sid) : [];
    if (!delivered.size || !q.some((e) => e && delivered.has(e._queued_at))) return;
    saveQueue(sid, q.filter((e) => !(e && delivered.has(e._queued_at)))); // re-renders the card
  }

  // Queued messages don't wait for the whole reply: while a Claude Code worker runs, each one is
  // handed to it (like typing ahead in Claude Code), oldest first, with its files.
  let forwarding = false;
  const askTried = new Set(); // queued while no live Claude worker: offered to Tabbie once as Ask / Pause / Cancel
  async function forward() {
    const sid = curSid();
    hookLoadSession(); // no-op once hooked
    hookMirror();
    tryRestore(sid); // start-up load that ran before this file was hooked in
    dropDelivered(sid);
    syncSent(sid);
    if (runningFor(sid)) liveQueue(sid).forEach((e) => e && held.delete(e._queued_at)); // a run is going: they follow it as usual
    for (const e of sid ? liveQueue(sid) : []) if (e && !e._up && !e.__upl && !e.__tried && realFiles(e).length) { e.__tried = 1; upload(sid, e).then((up) => up && mirrorWrite(sid, liveQueue(sid))); }
    if (forwarding || !sid || !runningFor(sid)) return;
    const next = liveQueue(sid).find((e) => e && (entryText(e) || realFiles(e).length) && !pushing.has(e._queued_at)
      && !askTried.has(e._queued_at));
    if (!next) return;
    forwarding = true;
    try {
      if (await workerOpen(sid)) await pushNow(sid, next._queued_at, 'queue');
      else { askTried.add(next._queued_at); await pushNow(sid, next._queued_at, 'ask-only'); } // Codex / no live worker
    } finally { forwarding = false; }
  }
  setInterval(forward, 2500);

  // ── restyle/augment upstream's card after each render ─────────────────────
  function decorate(sid) {
    const inner = document.getElementById('queueChips');
    if (!inner || !sid) return;
    const q = liveQueue(sid);
    const card = document.getElementById('queueCard');
    if (card) card.classList.add('hxq');
    if (!q.length) return;
    const running = runningFor(sid);

    let header = inner.querySelector('.queue-card-header');
    if (!header) {
      // Upstream only shows a header for 2+ items; give the single item one too.
      header = document.createElement('div');
      header.className = 'queue-card-header hxq-single';
      const lbl = document.createElement('span');
      lbl.textContent = '1 queued';
      const actions = document.createElement('span');
      actions.className = 'queue-card-header-actions';
      const hide = document.createElement('button');
      hide.className = 'queue-card-icon-btn';
      hide.type = 'button';
      hide.title = 'Hide queue';
      hide.setAttribute('aria-label', 'Hide queue panel');
      hide.innerHTML = icon('ArrowDown01Icon', 14);
      hide.onclick = () => {
        try { _queueCollapsed[sid] = true; } catch (_) {}
        if (card) card.classList.remove('visible');
        try { _updateQueuePill(sid, liveQueue(sid).length); } catch (_) {}
      };
      actions.appendChild(hide);
      header.appendChild(lbl);
      header.appendChild(actions);
      inner.insertBefore(header, inner.firstChild);
    }
    let hint = header.querySelector('.hxq-hint');
    if (!hint) {
      hint = document.createElement('span');
      hint.className = 'hxq-hint';
      header.firstChild.after(hint);
    }
    // Items go to a live Claude worker within seconds (the forwarder below), not after the reply.
    const toClaude = () => running && workerTakes(sid) && liveQueue(sid).some((e) => entryText(e) || realFiles(e).length);
    const said = toClaude();
    hint.textContent = said ? 'goes to Tabbie in a moment' : running ? 'sends after this reply'
      : q.some((e) => e && unread.has(e._queued_at)) ? 'not read yet, send it when you like'
      : q.some((e) => e && restoredTs.has(e._queued_at)) ? 'kept from before the reload' : 'sends next';
    if (running && (liveCache.sid !== sid || Date.now() - liveCache.at >= 4000)) {
      workerOpen(sid).then(() => { if (hint.isConnected && toClaude() !== said) decorate(sid); });
    }

    const rows = inner.querySelectorAll('.queue-card-row');
    rows.forEach((row, i) => {
      const entry = q[i];
      const ts = entry && entry._queued_at;
      let btn = row.querySelector('.hxq-now');
      if (!btn) {
        btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'hxq-now';
        btn.setAttribute('draggable', 'false');
        btn.innerHTML = icon('ArrowUp02Icon', 13) + '<span>Send now</span>';
        const del = row.querySelector('.queue-card-icon-btn');
        row.insertBefore(btn, del || null);
      }
      // Edit: the text is already editable in place; this makes it obvious (and works with one tap on a phone)
      let ed = row.querySelector('.hxq-edit');
      if (!ed) {
        ed = document.createElement('button');
        ed.type = 'button';
        ed.className = 'hxq-edit queue-card-icon-btn';
        ed.title = 'Edit'; ed.setAttribute('aria-label', 'Edit queued message');
        ed.innerHTML = icon('Edit02Icon', 15);
        ed.addEventListener('mousedown', (ev) => ev.preventDefault());
        ed.onclick = (ev) => {
          ev.stopPropagation();
          const t = row.querySelector('.queue-card-text');
          if (!t) return;
          t.focus();
          try { const r = document.createRange(); r.selectNodeContents(t); r.collapse(false); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); } catch (_) {}
        };
        row.insertBefore(ed, btn);
      }
      const del = row.querySelector('.queue-card-icon-btn:not(.hxq-edit)');
      if (del && !del.dataset.hxqDel) { del.dataset.hxqDel = '1'; del.classList.add('hxq-del'); del.title = 'Cancel'; del.setAttribute('aria-label', 'Cancel queued message'); }
      btn.dataset.ts = String(ts);
      btn.title = running ? 'Push into the running reply now' : 'Send this now';
      btn.setAttribute('aria-label', btn.title);
      btn.disabled = pushing.has(ts);
      btn.onclick = (ev) => { ev.stopPropagation(); btn.disabled = true; pushNow(sid, ts); };
    });
  }

  function wrap(name, after) {
    const orig = window[name];
    if (typeof orig !== 'function' || orig.__hxq) return false;
    const w = function () { const r = orig.apply(this, arguments); try { after.apply(this, arguments); } catch (_) {} return r; };
    w.__hxq = true;
    window[name] = w;
    return true;
  }

  // ── 3. composer: ⌘/Ctrl+Enter while busy ─────────────────────────────────
  function composerCanPush() {
    const s = st(), msg = document.getElementById('msg');
    if (!s || !s.busy || !s.activeStreamId || !msg || msg.disabled) return false;
    const v = msg.value.trim();
    if (!v && !(s.pendingFiles && s.pendingFiles.length)) return false;
    if (v.startsWith('/')) return false; // slash commands keep their own busy handling
    return window._defaultMessageMode === 'queue';
  }
  async function composerPushNow() {
    const s = st(), sid = curSid();
    if (!composerCanPush() || !sid) return false;
    const before = new Set(liveQueue(sid).map((e) => e && e._queued_at));
    await send(); // upstream queues it (mode is 'queue' while busy): files, model, draft handling
    const added = liveQueue(sid).filter((e) => e && !before.has(e._queued_at));
    const last = added[added.length - 1];
    if (last) await pushNow(sid, last._queued_at);
    return true;
  }
  // One send button: the small "Send now" beside it is gone (the normal send queues while a reply runs, and a
  // queued row keeps its own Send now). Clear any copy an older build left in the composer.
  function syncNowBtn() {
    document.querySelectorAll('.hxq-composer-now').forEach((b) => b.remove());
  }
  function busyPlaceholder() {
    const s = st(), msg = document.getElementById('msg');
    if (!s || !msg || !s.busy || !s.activeStreamId || msg.value) return;
    if (window._defaultMessageMode !== 'queue' || !window._showBusyPlaceholderHint) return;
    msg.placeholder = `Enter to queue · ${CHORD} to send now`;
  }

  function onKey(e) {
    if (e.key !== 'Enter' || e.isComposing || e.altKey) return;
    if (!e.target || e.target.id !== 'msg') return;
    const sendKey = window._sendKey || 'enter';
    // ⌘/Ctrl+Enter, or ⌘/Ctrl+Shift+Enter when ⌘/Ctrl+Enter is the user's send key.
    const mod = e.metaKey || e.ctrlKey;
    const chord = sendKey === 'ctrl+enter' ? (mod && e.shiftKey) : (mod && !e.shiftKey);
    if (!chord || !composerCanPush()) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    composerPushNow();
    armSwallow(e.target);
  }

  // ── 5. composer Enter fixes ────────────────────────────────────────────────
  // Queueing clears #msg synchronously inside upstream's keydown (a normal send clears it only after
  // an await), so a line break that still arrives for that Enter (a separate keypress/char event, as
  // CDP-driven input sends) lands in the now-empty box. Drop a bare newline right after such an Enter.
  let swallowUntil = 0;
  function armSwallow(box) { if (box && !box.value) swallowUntil = Date.now() + 400; }
  function onKeyAfter(e) { // bubble phase on document: after upstream's #msg handler
    if (e.key === 'Enter' && e.defaultPrevented && e.target && e.target.id === 'msg') armSwallow(e.target);
  }
  const isBreak = (e) => e.inputType === 'insertLineBreak' || e.inputType === 'insertParagraph'
    || (e.inputType === 'insertText' && /^[\r\n]+$/.test(e.data || ''));
  function onBeforeInput(e) {
    if (!e.target || e.target.id !== 'msg' || Date.now() > swallowUntil || e.target.value || !isBreak(e)) return;
    e.preventDefault();
    swallowUntil = 0;
  }
  function onInput(e) { // backstop when no cancelable beforeinput came first
    const box = e.target;
    if (!box || box.id !== 'msg' || Date.now() > swallowUntil || !box.value || box.value.trim()) return;
    box.value = '';
    swallowUntil = 0;
    try { autoResize(); } catch (_) {}
  }

  // Slash menu: Enter picks the highlighted command, so with "/limit" already typed it only closed
  // the menu and a 2nd Enter sent. When the text already is that command exactly, close the menu
  // (marked dismissed so a late refresh can't reopen it) and let upstream's handler send as usual.
  function itemCommand(item) {
    if (!item || item.classList.contains('cmd-item-path')) return null;
    const parent = item.querySelector('.cmd-item-parent'), sub = item.querySelector('.cmd-item-subarg');
    if (parent && sub) return `${parent.textContent.trim()} ${sub.textContent.trim()}`;
    const name = item.querySelector('.cmd-item-name');
    const first = name && name.firstChild;
    return first && first.nodeType === 3 ? first.textContent.trim() : null; // "/name" before the arg/badge spans
  }
  function onSlashEnter(e) {
    if (e.key !== 'Enter' || e.shiftKey || e.altKey || e.isComposing || e.keyCode === 229) return;
    const box = e.target;
    if (!box || box.id !== 'msg') return;
    const dd = document.getElementById('cmdDropdown');
    if (!dd || !dd.classList.contains('open')) return;
    const sendKey = window._sendKey || 'enter';
    if (sendKey === 'shift+enter') return;
    // Only where upstream's plain path would send this Enter (phones keep Enter = newline).
    const touch = has('_isTouchOnlyDevice') && _isTouchOnlyDevice();
    if ((sendKey === 'ctrl+enter' || touch) && !(e.ctrlKey || e.metaKey)) return;
    const items = dd.querySelectorAll('.cmd-item');
    const item = dd.querySelector('.cmd-item.selected') || (items.length === 1 ? items[0] : null);
    const cmd = itemCommand(item);
    const text = box.value || '';
    const at = has('_activeSlashCommandOffset') ? _activeSlashCommandOffset(text) : (text.startsWith('/') ? 0 : -1);
    if (!cmd || at < 0 || text.slice(at).trim() !== cmd) return;
    try { hideCmdDropdown(); markSlashDropdownDismissed(); } catch (_) { return; }
  }

  // The queue card and the "while you were away" strip share the space above the composer: the strip (and the
  // jump button) sit on top of the card while it shows, instead of over it.
  function watchCard() {
    const card = document.getElementById('queueCard'), inner = document.getElementById('queueChips');
    if (!card || !inner || card.__hxqWatch) return;
    card.__hxqWatch = true;
    const sync = () => {
      const h = card.classList.contains('visible') ? Math.ceil(inner.offsetHeight) + 10 : 0; // the card itself is a zero-height wrapper; 10 = its own gap to the box
      if (document.documentElement.style.getPropertyValue('--hxq-h') === h + 'px') return;
      document.documentElement.style.setProperty('--hxq-h', h + 'px');
      window.dispatchEvent(new Event('hxq-height'));
    };
    new MutationObserver(sync).observe(card, { attributes: true, attributeFilter: ['class'] });
    if (typeof ResizeObserver === 'function') new ResizeObserver(sync).observe(inner);
    sync();
  }

  let tries = 0;
  (function init() {
    const ready = ['_renderQueueChips', 'updateSendBtn', 'send'].every(has);
    if (!ready) { if (++tries < 100) setTimeout(init, 100); return; }
    wrap('_renderQueueChips', (sid) => decorate(sid));
    wrap('updateSendBtn', () => { syncNowBtn(); busyPlaceholder(); });
    wrap('_applyBusyComposerPlaceholder', busyPlaceholder);
    // Upstream's own steer chip (Codex / hub path): plainer label than "Steer".
    wrap('_showSteerIndicator', () => {
      const b = document.querySelector('#msgInner .steer-indicator .steer-badge') // upstream keeps only one;
      if (b) b.textContent = 'Sent to Tabbie';
    });
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('keydown', onSlashEnter, true);
    document.addEventListener('keydown', onKeyAfter);
    document.addEventListener('beforeinput', onBeforeInput, true);
    document.addEventListener('input', onInput, true);
    watchCard();
    // don't sit in the queue for up to a whole check: it's on its way as soon as you send it
    wrap('queueSessionMessage', () => setTimeout(forward, 30));
    watchTranscript();
    setInterval(watchTranscript, 2000); // the transcript node can be replaced
    hookLoadSession();
    // The start-up load may already be under way (unhooked): retry briefly until its messages land.
    const t0 = Date.now();
    const early = setInterval(() => { tryRestore(curSid()); if (!persisted.has(curSid()) || Date.now() - t0 > 15000) clearInterval(early); }, 250);
    const msg = document.getElementById('msg');
    if (msg) msg.addEventListener('input', syncNowBtn);
    syncNowBtn();
    const sid = curSid();
    if (sid) { try { delete _queueRenderKeys[sid]; updateQueueBadge(sid); } catch (_) {} }
  })();
})();
