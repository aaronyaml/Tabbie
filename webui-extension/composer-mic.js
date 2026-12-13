/* Hermes — composer mic: dictation sits where the send button was.
 * Upstream owns dictation (hermes-webui/static/boot.js: #btnMic, browser speech or MediaRecorder ->
 * /api/transcribe, which runs local Whisper when faster-whisper is installed) and the send button
 * (ui.js updateSendBtn: disabled while there's nothing to send). This file only places and draws them:
 *   - #btnMic moves from the left group into .composer-right, straight before #btnSend, and goes back
 *     there whenever upstream's control ordering (boot.js _applyComposerControlOrder) pulls it left
 *   - its icon is the Hugeicons mic, drawn plain like the "+" (composer-mic.css)
 *   - the send button hides while it's disabled and slides in from the right once there's something
 *     to send, nudging the mic left (composer-mic.css)
 */
(() => {
  'use strict';
  if (window.__hxComposerMic) return;
  window.__hxComposerMic = true;

  const icon = (n, s) => (typeof window.hxIcon === 'function' ? window.hxIcon(n, s) : '');

  function place() {
    const mic = document.getElementById('btnMic');
    const send = document.getElementById('btnSend');
    if (!mic || !send || !send.parentNode) return;
    if (mic.nextElementSibling !== send) send.parentNode.insertBefore(mic, send);
    if (!mic.dataset.hxMic) {
      const svg = icon('Mic01Icon', 20);
      if (svg) { mic.dataset.hxMic = '1'; mic.innerHTML = svg; }
    }
  }


  function start() {
    place();
    const footer = document.querySelector('.composer-footer');
    // place() is a no-op once the mic is in place, so its own move doesn't loop
    if (footer) new MutationObserver(place).observe(footer, { childList: true, subtree: true });
    // hugeicons.js may arrive after this file; draw the icon once it has
    let tries = 0;
    const t = setInterval(() => { place(); if (document.getElementById('btnMic')?.dataset.hxMic || ++tries > 40) clearInterval(t); }, 250);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
