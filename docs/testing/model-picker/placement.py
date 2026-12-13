"""Acceptance test: the model chip sits in the composer row with the same spacing as the controls beside it.

Upstream's composer-control ordering (hermes-webui/static/boot.js _applyComposerControlOrder) moves every
left-group control up beside Attach, which used to leave the model chip stranded past the divider with a wide
gap. This loads the real upstream composer markup (index.html, scripts stripped) with every Tabbie stylesheet,
runs the picker, apple-skin's phone pill and the workspace chip, replays that reordering, then checks the chip comes straight after
the workspace chip, no divider sits in the row, and the gaps match. Desktop and iPhone width.
Run:  docs/testing/headless-chrome && python3 docs/testing/model-picker/placement.py [shots_dir]
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import http.server
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")

spec = importlib.util.spec_from_file_location("mp_flow", HERE / "flow.py")
flow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flow)


def page() -> bytes:
    ext = json.loads((ROOT / "webui-extension/extensions.json").read_text())["extensions"]
    css = "".join(f'<link rel="stylesheet" href="/ext/{c}">' for e in ext for c in e.get("stylesheets", []))
    html = (ROOT / "hermes-webui/static/index.html").read_text()
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)  # markup + styles only
    html = re.sub(r"<link[^>]*https://[^>]*>", "", html)
    html = html.replace('href="static/', 'href="/static/')
    mock = (HERE / "index.html").read_text()
    mock = mock[mock.index("<script>"):mock.index("</script>") + 9]  # the same helper mock flow.py uses
    html = html.replace("</head>", css + mock + "</head>")
    html = html.replace("</body>", '<script src="/ext/hugeicons.js"></script><script src="/ext/apple-skin.js"></script><script src="/ext/composer-workspace.js"></script>'
                        '<script src="/ext/model-picker.js"></script></body>')
    return html.encode()


class Handler(flow.Handler):
    def translate_path(self, path):
        path = path.split("?")[0]
        if path.startswith("/static/"):
            return str(ROOT / "hermes-webui/static" / path[8:])
        return super().translate_path(path)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            body = PAGE
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


DRIVER = r'''
import json, os, time
URL, SHOTS = os.environ["MP_URL"], os.environ["MP_SHOTS"]
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)))
    if not ok: fails.append(what)
# upstream's reordering, as in boot.js: every left-group control, in its default order, moved up after the first
REORDER = """(() => { const sels=['#btnAttach','#btnSavedPrompts','#btnMic','#profileChipWrap','.composer-ws-wrap','.composer-model-wrap',
  '#composerReasoningWrap','#btnVoiceMode','#yoloPill','#composerMobileConfigBtn','#providerQuotaChip','#composerToolsetsWrap'];
  const nodes=sels.map(s=>document.querySelector(s)).filter(Boolean); const parent=nodes[0].parentNode;
  const marker=document.createComment('order'); parent.insertBefore(marker,nodes[0]); let ref=marker;
  nodes.forEach(n=>{ parent.insertBefore(n,ref.nextSibling); ref=n; }); marker.remove(); })()"""
ROW = """(() => { const l=document.querySelector('.composer-left');
  const vis=[...l.children].filter(c=>c.getClientRects().length && getComputedStyle(c).visibility!=='hidden' && c.getBoundingClientRect().right>0);
  const box=(el)=>{const r=el.getBoundingClientRect(); return {id: el.id||el.className.toString().split(' ')[0], l: Math.round(r.left*10)/10, r: Math.round(r.right*10)/10, w: Math.round(r.width)}};
  const chip=document.getElementById('hxModelChip'), ws=document.getElementById('composerWorkspaceChip');
  const pill=document.getElementById('composerMobileConfigBtn');
  const wrap=pill && pill.getClientRects().length ? pill : document.querySelector('.composer-model-wrap');
  return {row: vis.map(box), afterWrap: !!wrap && wrap.nextSibling===chip, wsChip: ws && ws.getClientRects().length ? box(ws) : null,
    chip: chip && chip.getClientRects().length ? box(chip) : null, label: (document.querySelector('.hx-mp-chip-label')||{}).textContent||'',
    divider: [...document.querySelectorAll('.composer-left > .composer-divider')].some(d=>d.getClientRects().length),
    rowGap: parseFloat(getComputedStyle(l).gap)}; })()"""

def run(tag, w, h, mobile):
    cdp("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=3 if mobile else 2, mobile=mobile)
    cdp("Page.reload"); time.sleep(2)
    cdp("Page.bringToFront")
    js("document.getElementById('composerWorkspaceLabel').textContent='General'; const ml=document.getElementById('composerMobileWorkspaceLabel'); if (ml) ml.textContent='General'; document.getElementById('composerWorkspaceChip').disabled=false")
    for _ in range(30):
        if js("!!document.getElementById('hxModelChip')"): break
        time.sleep(0.2)
    js(REORDER)  # what upstream does once settings load, after the chip already exists
    time.sleep(1.2)  # the picker's 700 ms tick puts the chip back
    st = js(ROW)
    check(st["chip"] is not None and st["label"] == "Opus Latest", f"{tag}: model chip shows Opus Latest", st)
    check(st["afterWrap"], f"{tag}: chip stays straight after the workspace control after upstream reorders the row", st["row"])
    check(not st["divider"], f"{tag}: no divider splits the model chip off", st["row"])
    ids = [b["id"] for b in st["row"]]
    # ChatGPT-style bar (gpt-look.css): the workspace moved into the + menu, so the row is + then the model
    check(st["wsChip"] is None and "composerMobileConfigBtn" not in ids and "composer-ws-wrap" not in ids,
          f"{tag}: no workspace chip in the bar (it's in the + menu): {ids}", st["row"])
    check("btnAttach" in ids and ids.index("hxModelChip") == ids.index("btnAttach") + 1, f"{tag}: model chip comes straight after the +: {ids}")
    gaps = [round(b["l"] - a["r"], 1) for a, b in zip(st["row"], st["row"][1:])]
    check(all(abs(g - st["rowGap"]) < 0.6 for g in gaps), f"{tag}: every gap in the row is the same ({gaps})", st["row"])
    lk = js("""(() => { const a=document.getElementById('btnAttach'), r=a.getBoundingClientRect(), p=getComputedStyle(a,'::before');
      const m=document.getElementById('hxModelChip'), ac=getComputedStyle(a), mc=getComputedStyle(m), lc=getComputedStyle(m.querySelector('.hx-mp-chip-label'));
      const shown=(s)=>{ const e=m.querySelector(s); return !!e && e.getClientRects().length>0; };
      return {w:r.width, h:r.height, plus: p.display!=='none' && p.content!=='none' && parseFloat(p.width)>0, svg: [...a.querySelectorAll('svg')].some(s=>s.getClientRects().length),
        attach: ac.backgroundColor, chip: mc.backgroundColor, border: ac.borderTopWidth, shadow: ac.boxShadow,
        color: ac.color, labelColor: lc.color, icon: shown('.hx-mp-chip-ic'), chev: shown('.hx-mp-chip-chev')}; })()""")
    clear = lambda c: c in ("transparent", "rgba(0, 0, 0, 0)")
    check(abs(lk["w"] - lk["h"]) < 0.5, f"{tag}: + button is a circle ({lk['w']}x{lk['h']})", lk)
    check(lk["plus"] and not lk["svg"], f"{tag}: + shows a plain plus (no paperclip)", lk)
    check(clear(lk["attach"]) and lk["border"] == "0px" and lk["shadow"] == "none", f"{tag}: + has no background behind it", lk)
    check(clear(lk["chip"]) and not lk["icon"] and not lk["chev"], f"{tag}: model is plain text: no pill, icon or chevron", lk)
    check(lk["color"] == lk["labelColor"], f"{tag}: + is the same colour as the model name", lk)
    box = js("(() => { const r=document.querySelector('.composer-footer').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()")
    capture_screenshot(os.path.join(SHOTS, f"mp-row-{tag}.png"))
    print("FOOTER", tag, json.dumps(box))

new_tab(URL)
try:
    run("desktop", 1280, 820, False)
    run("iphone", 430, 932, True)
finally:
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    flow.CAT = flow.catalog()
    PAGE = page()
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, BU_NAME="headless", BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
               MP_URL=f"http://127.0.0.1:{srv.server_address[1]}/", MP_SHOTS=str(SHOTS))
    out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=env, capture_output=True, timeout=180)
    srv.shutdown()
    print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
    sys.exit(0 if "RESULT ALL PASSED" in out.stdout else 1)
