/* Tabbie — one shared page watcher. Several extensions re-scan the page when it changes; while a reply
 * streams the page changes on every chunk, so each of them ran up to 60 times a second. Subscribers here
 * share one MutationObserver and run together at most every 150 ms (the first change runs at once).
 *   window.hxDom.on(fn)   fn() after page changes (DOM nodes or text)
 * Also: a class add/remove/toggle or a `hidden` write that changes nothing is a no-op here. The browser still
 * reports those as attribute changes, and page watchers that tidy classes on each change (the sidebar, the
 * rail's More button, upstream's nav mirrors) then fed each other forever, freezing the page (seen going
 * from Settings to Logs on a phone).
 */
(() => {
  'use strict';
  if (window.hxDom) return;
  (function quietNoops() {
    const T = DOMTokenList.prototype;
    if (T.__hxQuiet) return;
    T.__hxQuiet = true;
    const add = T.add, remove = T.remove, toggle = T.toggle;
    T.add = function (...t) { for (const x of t) if (!this.contains(x)) return add.apply(this, t); };
    T.remove = function (...t) { for (const x of t) if (this.contains(x)) return remove.apply(this, t); };
    T.toggle = function (t, force) {
      if (force === undefined) return toggle.call(this, t);
      const on = !!force;
      if (this.contains(t) === on) return on;
      return toggle.call(this, t, on);
    };
    const d = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'hidden');
    if (d && d.set) Object.defineProperty(HTMLElement.prototype, 'hidden', { configurable: true, enumerable: d.enumerable, get: d.get,
      set(v) { if (typeof v === 'boolean' && d.get.call(this) === v) return; d.set.call(this, v); } });
  })();
  const subs = [];
  const GAP = 150;
  let last = 0, timer = 0;
  function run() {
    timer = 0;
    last = performance.now();
    for (const fn of subs) { try { fn(); } catch (e) { console.warn('hxDom subscriber', e); } }
  }
  function changed() {
    if (timer) return;
    const wait = Math.max(0, last + GAP - performance.now());
    timer = setTimeout(() => requestAnimationFrame(run), wait);
  }
  const mo = new MutationObserver(changed);
  function start() { mo.observe(document.body, { childList: true, subtree: true, characterData: true }); }
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start, { once: true });
  window.hxDom = { on(fn) { subs.push(fn); } };
})();
