"""Acceptance test: the composer mic sits where send was, and send slides in once there's something to send.

Loads the real upstream composer markup (index.html, scripts stripped) with every Tabbie stylesheet and the
composer scripts (as placement.py does), shows the mic the way boot.js does, then checks, desktop and iPhone:
the mic is the last control on the right with no fill, in the "+"'s grey; with an empty draft send is hidden;
once send is enabled it slides in at the right edge and the mic moves left by its width; upstream's control
reordering can't pull the mic back left; recording turns it red.
Run:  docs/testing/headless-chrome && python3 docs/testing/composer-mic/mic.py [shots_dir]
"""
import http.server
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")

spec = importlib.util.spec_from_file_location("mp_place", ROOT / "docs/testing/model-picker/placement.py")
place = importlib.util.module_from_spec(spec)
spec.loader.exec_module(place)


def page() -> bytes:
    html = place.page().decode()
    return html.replace("</body>", '<script src="/ext/composer-mic.js"></script></body>').encode()


class Handler(place.Handler):
    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)
            return
        super().do_GET()


DRIVER = r'''
import json, os, time
URL, SHOTS = os.environ["MP_URL"], os.environ["MP_SHOTS"]
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)))
    if not ok: fails.append(what)
REORDER = """(() => { const sels=['#btnAttach','#btnSavedPrompts','#btnMic','#profileChipWrap','.composer-ws-wrap','.composer-model-wrap',
  '#composerReasoningWrap','#btnVoiceMode','#yoloPill','#composerMobileConfigBtn','#providerQuotaChip','#composerToolsetsWrap'];
  const nodes=sels.map(s=>document.querySelector(s)).filter(Boolean); const parent=nodes[0].parentNode;
  const marker=document.createComment('order'); parent.insertBefore(marker,nodes[0]); let ref=marker;
  nodes.forEach(n=>{ parent.insertBefore(n,ref.nextSibling); ref=n; }); marker.remove(); })()"""
STATE = """(() => { const m=document.getElementById('btnMic'), s=document.getElementById('btnSend'), a=document.getElementById('btnAttach');
  const R=(el)=>{const r=el.getBoundingClientRect(); return {l:Math.round(r.left*10)/10, r:Math.round(r.right*10)/10, w:Math.round(r.width*10)/10, h:Math.round(r.height*10)/10}};
  const right=document.querySelector('.composer-right'), box=document.querySelector('.composer-box').getBoundingClientRect();
  const mc=getComputedStyle(m), sc=getComputedStyle(s), ac=getComputedStyle(a);
  return {inRight: m.parentNode===right, beforeSend: m.nextElementSibling===s, mic: R(m), send: R(s), sendOpacity: parseFloat(sc.opacity),
    sendClick: sc.pointerEvents, micShown: mc.display!=='none' && m.getClientRects().length>0, micBg: mc.backgroundColor, micColor: mc.color,
    attachColor: ac.color, micBorder: mc.borderTopWidth, micShadow: mc.boxShadow, micSvg: !!m.querySelector('svg') && m.querySelector('svg').getBoundingClientRect().width,
    gap: parseFloat(getComputedStyle(right).columnGap), rightEdge: Math.round(right.getBoundingClientRect().right*10)/10}; })()"""

def run(tag, w, h, mobile):
    cdp("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=3 if mobile else 2, mobile=mobile)
    cdp("Page.reload"); time.sleep(2)
    cdp("Page.bringToFront")
    # what boot.js does once it knows the browser can dictate; send starts disabled (empty draft)
    js("document.getElementById('btnMic').style.display=''; document.getElementById('btnSend').disabled=true")
    time.sleep(0.8)
    st = js(STATE)
    check(st["inRight"] and st["beforeSend"], f"{tag}: mic sits in the right group, straight before send", st)
    check(st["micShown"] and abs(st["mic"]["w"] - 40) < 0.6 and abs(st["mic"]["h"] - 40) < 0.6, f"{tag}: mic shows as a 40px button", st)
    clear = lambda c: c in ("transparent", "rgba(0, 0, 0, 0)")
    check(clear(st["micBg"]) and st["micBorder"] == "0px" and st["micShadow"] == "none", f"{tag}: mic has no background, border or shadow", st)
    check(st["micColor"] == st["attachColor"], f"{tag}: mic is the same grey as the +", st)
    check(st["micSvg"] and st["micSvg"] >= 18, f"{tag}: mic draws its icon", st)
    check(st["send"]["w"] < 0.6 and st["sendOpacity"] == 0 and st["sendClick"] == "none", f"{tag}: empty draft: send is hidden", st)
    check(abs(st["mic"]["r"] - st["rightEdge"]) < 0.6, f"{tag}: empty draft: mic is at the right edge", st)
    empty = st
    capture_screenshot(os.path.join(SHOTS, f"mic-{tag}-empty.png"))
    js("document.getElementById('msg').value='Hello there'; document.getElementById('btnSend').disabled=false")
    tr = js("getComputedStyle(document.getElementById('btnSend')).transitionProperty")
    check(all(p in tr for p in ("max-width", "transform", "opacity")), f"{tag}: send animates in (transitions: {tr})", tr)
    time.sleep(1)
    st = js(STATE)
    check(abs(st["send"]["w"] - 40) < 0.6 and st["sendOpacity"] == 1, f"{tag}: with text: send shows at full size", st)
    check(abs(st["send"]["r"] - st["rightEdge"]) < 0.6, f"{tag}: with text: send is at the right edge", st)
    shift = round(empty["mic"]["l"] - st["mic"]["l"], 1)
    check(abs(shift - (40 + st["gap"])) < 0.6, f"{tag}: with text: mic moved left by send's width plus the gap ({shift}px)", st)
    check(st["micShown"], f"{tag}: with text: mic still shows", st)
    capture_screenshot(os.path.join(SHOTS, f"mic-{tag}-typing.png"))
    js(REORDER); time.sleep(0.3)
    st = js(STATE)
    check(st["inRight"] and st["beforeSend"], f"{tag}: upstream reordering doesn't pull the mic back left", st)
    js("document.getElementById('btnMic').classList.add('recording')"); time.sleep(0.8)
    rec = js("getComputedStyle(document.getElementById('btnMic')).color")
    check(rec != st["micColor"], f"{tag}: recording turns the mic red ({rec})", rec)
    capture_screenshot(os.path.join(SHOTS, f"mic-{tag}-recording.png"))
    js("document.getElementById('btnMic').classList.remove('recording'); document.getElementById('msg').value=''; document.getElementById('btnSend').disabled=true")
    time.sleep(1)
    st = js(STATE)
    check(st["send"]["w"] < 0.6 and abs(st["mic"]["r"] - st["rightEdge"]) < 0.6, f"{tag}: draft cleared: send hides, mic back at the right edge", st)
    js("document.getElementById('btnMic').style.display='none'"); time.sleep(0.2)
    check(not js(STATE)["micShown"], f"{tag}: mic stays hidden when the browser can't dictate", None)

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
    place.flow.CAT = place.flow.catalog()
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
