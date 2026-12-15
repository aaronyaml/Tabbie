/* Tabbie: swipe a chat left in the sidebar to delete it (plain JS, no build step). Pairs with swipe-delete.css.
 * Replaces upstream's row swipe (sessions.js), which resized its badge and label on every touch move and tinted and
 * ringed the row: it stuttered and snapped. Here the row follows the finger with one transform per frame, the red
 * button comes in behind it, and upstream never sees the sideways moves. Right swipes (archive) do nothing: Tabbie
 * has no archive. Letting go past the button asks first, as before; short of it the row glides back.
 */
(() => {
  'use strict';
  if (window.__hxSwipeDelete) return;
  window.__hxSwipeDelete = true;
  const OPEN = 72, FLICK = -0.5, CLAIM = 6; // px to pull; px/ms; px sideways that make it a swipe (upstream's tap limit is 5)
  const ROW = '#sessionList .session-child-session-fork, #sessionList .session-item';
  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');
  let g = null, raf = 0;

  const sidOf = (row) => row.dataset.sid || (row.querySelector('[data-sid]') || { dataset: {} }).dataset.sid || '';
  function blocked() {
    try { return !!(_sessionSelectMode || _renamingSid); } catch (_) { return false; }
  }
  function paint() {
    raf = 0;
    if (!g || !g.on) return;
    if (!g.row.isConnected) { // the list was redrawn under the finger: carry on with the new row
      const row = [...document.querySelectorAll(ROW)].find((r) => sidOf(r) === g.sid);
      if (!row) { g = null; return; }
      dress(g, row);
    }
    const x = g.dx >= 0 ? 0 : g.dx > -OPEN ? g.dx : -OPEN - (-g.dx - OPEN) * 0.3; // 1:1, then it resists
    g.x = x;
    g.row.style.transform = `translate3d(${x}px,0,0)`;
    const k = Math.min(1, -x / OPEN);
    g.btn.style.opacity = String(k);
    g.btn.style.transform = `scale(${0.6 + 0.4 * k})`;
    const ready = g.dx <= -OPEN;
    if (ready !== g.ready) { g.ready = ready; try { if (ready && navigator.vibrate) navigator.vibrate(8); } catch (_) {} }
  }
  function dress(s, row) {
    s.row = row;
    row.querySelectorAll(':scope > .hx-swipe-del').forEach((b) => b.remove());
    s.btn = document.createElement('span');
    s.btn.className = 'hx-swipe-del';
    s.btn.setAttribute('aria-hidden', 'true');
    s.btn.innerHTML = icon('Delete02Icon', 20);
    row.classList.remove('hx-swipe-settle');
    row.classList.add('hx-swiping');
    row.appendChild(s.btn);
  }
  function settle(s, x, done) {
    const { row, btn } = s;
    row.classList.add('hx-swipe-settle');
    row.style.transform = `translate3d(${x}px,0,0)`;
    btn.style.opacity = x ? '1' : '0';
    btn.style.transform = x ? 'scale(1)' : 'scale(.6)';
    if (x) return;
    setTimeout(() => {
      if (g && g.row === row) return; // already being swiped again
      btn.remove(); row.style.transform = '';
      row.classList.remove('hx-swiping', 'hx-swipe-settle');
      if (done) done();
    }, 300);
  }
  async function commit(s) {
    settle(s, -OPEN);
    let ok = false;
    try {
      const snap = typeof _sessionSnapshotById === 'function' ? _sessionSnapshotById(s.sid) : null;
      if (snap && ((typeof _isCliSession === 'function' && _isCliSession(snap)) || (typeof _isMessagingSession === 'function' && _isMessagingSession(snap)))) {
        showToast('Imported chats can’t be deleted here', 3000);
      } else ok = await deleteSession(s.sid, () => Promise.resolve());
    } catch (_) {}
    if (!ok) settle(s, 0);
  }

  addEventListener('touchstart', (e) => {
    g = null;
    if (e.touches.length !== 1 || !e.target.closest || blocked()) return;
    const row = e.target.closest(ROW), sid = row && sidOf(row);
    if (!sid || e.target.closest('.session-actions, input, textarea')) return;
    const t = e.touches[0];
    g = { row, sid, x0: t.clientX, y0: t.clientY, dx: 0, x: 0, v: 0, lx: t.clientX, lt: performance.now(), on: false, side: false };
  }, { capture: true, passive: true });
  addEventListener('touchmove', (e) => {
    if (!g) return;
    const t = e.touches[0], dx = t.clientX - g.x0, dy = t.clientY - g.y0;
    if (!g.on) {
      if (Math.abs(dy) > 8 && Math.abs(dy) >= Math.abs(dx)) { g = null; return; } // scrolling the list
      if (Math.abs(dx) <= Math.abs(dy)) return;
      e.stopPropagation(); g.side = true; // sideways: upstream's own swipe must not start
      if (Math.abs(dx) < CLAIM) return;
      if (document.querySelector('.gx-hold-bg')) { g = null; return; } // held long enough for the menu: not a swipe
      g.on = true;
      // upstream lets go of this touch: no hold menu, no tap when it ends
      g.row.dispatchEvent(new Event('touchcancel'));
      g.row.dispatchEvent(new Event('pointercancel'));
      g.x0 += dx < 0 ? -CLAIM : CLAIM; // start from where it was claimed, so the row doesn't jump
      dress(g, g.row);
    }
    e.stopPropagation();
    if (e.cancelable) e.preventDefault();
    const now = performance.now();
    if (now > g.lt) { g.v = 0.6 * ((t.clientX - g.lx) / (now - g.lt)) + 0.4 * g.v; g.lx = t.clientX; g.lt = now; }
    g.dx = t.clientX - g.x0;
    if (!raf) raf = requestAnimationFrame(paint);
  }, { capture: true, passive: false });
  // child chats use pointer events upstream
  addEventListener('pointermove', (e) => { if (g && g.side && e.pointerType === 'touch') e.stopPropagation(); }, true);
  const end = (e) => {
    const s = g; g = null;
    if (!s || !s.on) return;
    e.stopPropagation();
    if (e.cancelable) e.preventDefault(); // no click on the chat
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    if (e.type === 'touchend' && (s.dx <= -OPEN || (s.v < FLICK && s.dx < -28))) commit(s);
    else settle(s, 0);
  };
  addEventListener('touchend', end, { capture: true, passive: false });
  addEventListener('touchcancel', (e) => { if (e.isTrusted) end(e); }, { capture: true, passive: true });
})();
