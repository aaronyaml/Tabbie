/* Tabbie — wait for the helper instead of showing a stale error (TB-HO-9).
 * Panels reach the helper (cc-agents sidecar) through api/extensions/cc-agents/sidecar/*. While the helper
 * or the WebUI is starting, restarting or waking from sleep, that proxy answers 502/503/504 or the request
 * fails outright. Each panel fetched once, showed "Failed to reach extension sidecar" and kept it until a
 * manual refresh, by which time the helper was up. This sits first in the manifest and:
 *  - retries helper GET/HEAD calls that fail that way, quietly, for up to ~8 s;
 *  - if it is still down, watches /health and fires `hx:helper-back` when it answers again (also after
 *    sleep/wake and coming back online), so panels reload by themselves;
 *  - exposes window.hxHelper { up, failMsg(status), isDown(status) } for one wording everywhere.
 * POSTs are never retried (they might not be safe to repeat).
 */
(() => {
  'use strict';
  if (window.__hxHelperWait) return;
  window.__hxHelperWait = true;

  const MARK = 'api/extensions/cc-agents/sidecar/';
  const HEALTH = 'api/extensions/cc-agents/sidecar/health';
  const DELAYS = [400, 800, 1600, 2400, 3000];   // ~8 s in total
  const TRANSIENT = new Set([502, 503, 504]);
  const MSG = 'Tabbie’s helper is starting or restarting. This will reconnect by itself.';
  const fetch0 = window.fetch;
  if (typeof fetch0 !== 'function') return;

  let up = true;
  let watching = null;
  const isDown = (status) => status === 0 || TRANSIENT.has(status);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const urlOf = (input) => (typeof input === 'string' ? input : (input && typeof input.url === 'string' ? input.url : String(input || '')));

  function setUp(next) {
    if (next === up) return;
    up = next;
    if (next) {
      try { window.dispatchEvent(new CustomEvent('hx:helper-back')); } catch (_) {}
    } else watch();
  }

  async function probe() {
    try {
      const r = await fetch0.call(window, HEALTH, { credentials: 'same-origin', cache: 'no-store' });
      return !isDown(r.status);   // 403 (no consent yet) still means it is running
    } catch (_) { return false; }
  }

  function watch() {
    if (watching) return;
    watching = setInterval(async () => {
      if (document.hidden) return;
      if (await probe()) { clearInterval(watching); watching = null; setUp(true); }
    }, 3000);
  }

  const wrapped = async function (input, init) {
    const url = urlOf(input);
    const method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
    if (url.indexOf(MARK) === -1 || (method !== 'GET' && method !== 'HEAD') || (init && init.signal)) {
      return fetch0.apply(this, arguments);
    }
    let last;
    for (let i = 0; ; i++) {
      try {
        const r = await fetch0.call(this, input, init);
        if (!isDown(r.status)) { setUp(true); return r; }
        last = r;
      } catch (e) {
        last = e;
      }
      if (i >= DELAYS.length) break;
      await sleep(DELAYS[i]);
    }
    setUp(false);
    if (last instanceof Response) return last;
    throw last;
  };
  wrapped.__hxHelperWait = true;
  // keep other wrappers (helper-consent's /health redirect) working: they wrap this one
  window.fetch = wrapped;

  // sleep/wake, network back: check straight away rather than waiting for the next panel call
  const recheck = () => { if (!document.hidden) probe().then((ok) => { if (ok) setUp(true); else setUp(false); }); };
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !up) recheck(); });
  window.addEventListener('online', recheck);
  window.addEventListener('pageshow', (e) => { if (e.persisted) recheck(); });

  window.hxHelper = {
    get up() { return up; },
    isDown,
    message: MSG,
    failMsg: (status, fallback) => (isDown(status) ? MSG : fallback),
  };
})();
