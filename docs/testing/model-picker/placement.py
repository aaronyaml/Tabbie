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
    if not mobile:
        check(ids.index("hxModelChip") == ids.index("composer-ws-wrap") + 1, f"{tag}: model chip comes straight after the workspace chip: {ids}")
        wsr = st["wsChip"]["r"]; gap = round(st["chip"]["l"] - wsr, 1)
        check(abs(gap - st["rowGap"]) < 0.6, f"{tag}: workspace -> model gap ({gap}px) is the row gap ({st['rowGap']}px)", st["row"])
        gaps = [round(b["l"] - a["r"], 1) for a, b in zip(st["row"], st["row"][1:])]
        check(all(abs(g - st["rowGap"]) < 0.6 for g in gaps), f"{tag}: every gap in the row is the same ({gaps})", st["row"])
    else:
        check("composerMobileConfigBtn" in ids and ids.index("hxModelChip") == ids.index("composerMobileConfigBtn") + 1,
              f"{tag}: phone: model chip right after the workspace pill: {ids}")
        lk = js("""(() => { const a=document.getElementById('btnAttach'), r=a.getBoundingClientRect(), p=getComputedStyle(a,'::before');
          const bg=(id)=>getComputedStyle(document.getElementById(id)).backgroundColor;
          const ac=getComputedStyle(a), mc=getComputedStyle(document.getElementById('hxModelChip'));
          const bars=(p.backgroundSize||'').match(/[\d.]+px/g)||[];
          return {w:r.width, h:r.height, plus: p.display!=='none' && p.content!=='none' && parseFloat(p.width)>0,
            pill: bg('composerMobileConfigBtn'), chip: bg('hxModelChip'), attach: bg('btnAttach'), border: ac.borderTopWidth, shadow: ac.boxShadow,
            color: ac.color, chipColor: mc.color, opacity: ac.opacity, chipOpacity: mc.opacity, bars: bars.map(parseFloat)}; })()""")
        check(abs(lk["w"] - lk["h"]) < 0.5, f"{tag}: phone: + button is a circle ({lk['w']}x{lk['h']})", lk)
        check(lk["plus"], f"{tag}: phone: + button shows its plus", lk)
        clear = lambda c: c in ("transparent", "rgba(0, 0, 0, 0)")
        check(clear(lk["pill"]) and clear(lk["chip"]), f"{tag}: phone: workspace and model have no pill behind them", lk)
        check(clear(lk["attach"]) and lk["border"] == "0px" and lk["shadow"] == "none", f"{tag}: phone: + has no background behind it", lk)
        check(lk["color"] == lk["chipColor"] and lk["opacity"] == lk["chipOpacity"], f"{tag}: phone: + is the same colour as Opus Latest", lk)
        check(lk["bars"][1:2] == [1.6] and lk["bars"][2:3] == [1.6], f"{tag}: phone: plus strokes are text weight (1.6px, the stem of the 14px/500 text)", lk)
        # General and Opus Latest: identical type, colour, size, icon and chevron
        same = js("""(() => { const g=document.getElementById('composerMobileConfigBtn'), m=document.getElementById('hxModelChip');
          const P=['color','fontSize','fontWeight','fontFamily','letterSpacing','lineHeight','opacity','backgroundColor','height','paddingLeft','paddingRight','columnGap'];
          const st=(el)=>{ if(!el) return null; const c=getComputedStyle(el), r=el.getBoundingClientRect(), o={h: Math.round(r.height*10)/10, mid: Math.round((r.top+r.height/2)*10)/10};
            P.forEach(k=>o[k]=c[k]); return o; };
          const pairs={button:[g,m], label:[g.querySelector('.hx-ws-label'), m.querySelector('.hx-mp-chip-label')],
            icon:[g.querySelector('.hx-wsc-ic svg'), m.querySelector('.hx-mp-chip-ic svg')], chevron:[g.querySelector('.hx-wsc-chev'), m.querySelector('.hx-mp-chip-chev')],
            chevronSvg:[g.querySelector('.hx-wsc-chev svg'), m.querySelector('.hx-mp-chip-chev svg')]};
          const out={}; for (const [k,[a,b]] of Object.entries(pairs)) { const A=st(a), B=st(b);
            out[k] = !A||!B ? {missing: [!!A, !!B]} : Object.fromEntries(Object.keys(A).filter(p=>p!=='paddingLeft'&&p!=='paddingRight'||k==='button').filter(p=>A[p]!==B[p]).map(p=>[p,[A[p],B[p]]])); }
          out.text=(g.querySelector('.hx-ws-label')||{}).textContent; out.oldIcon=getComputedStyle(g.querySelector('.hx-ws-label'),'::before').display; return out; })()""")
        for part in ("button", "label", "icon", "chevron", "chevronSvg"):
            check(same[part] == {}, f"{tag}: phone: General's {part} matches Opus Latest's exactly", same[part])
        check(same["oldIcon"] == "none", f"{tag}: phone: General shows one folder icon, not apple-skin's mask as well", same)
        # the + -> General gap reads the same as General -> Opus Latest (the plus glyph to the folder icon,
        # vs the end of General's chevron to the model icon; the + has no fill, so its 36px circle isn't seen)
        sp = js("""(() => { const R=(s)=>document.querySelector(s).getBoundingClientRect();
          const plus=R('#btnAttach'), fold=R('#composerMobileConfigBtn .hx-wsc-ic svg'), chev=R('#composerMobileConfigBtn .hx-wsc-chev svg'), brain=R('#hxModelChip .hx-mp-chip-ic svg');
          const glyph=parseFloat(getComputedStyle(document.getElementById('btnAttach'),'::before').backgroundSize);
          return {plusToGeneral: Math.round((fold.left-(plus.left+plus.width/2+glyph/2))*10)/10, generalToModel: Math.round((brain.left-chev.right)*10)/10}; })()""")
        check(abs(sp["plusToGeneral"] - sp["generalToModel"]) < 1, f"{tag}: phone: + -> General gap ({sp['plusToGeneral']}px) matches General -> Opus Latest ({sp['generalToModel']}px)", sp)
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
