"""Acceptance test: attachments as square tiles, HEIC previews, the swipeable image viewer, the Files view.

Starts a throwaway WebUI (temp HOME and state, a demo chat with seven attached files including a HEIC photo, a reply
that attaches a HEIC, a free 127.0.0.1 port, Tabbie's extensions and this checkout's patched server), drives it in the
headless test Chrome as an iPhone 15 Pro Max (dark and light) and on desktop, then stops it.
Checks:
  - the sent message's files are square tiles in one row that scrolls sideways, with no background behind pictures;
    on phones exactly three are in view
  - HEIC photos show a real picture (naturalWidth > 0) in the message, in the reply and in the composer tray
    (Chrome can't decode HEIC, so this exercises the server's JPEG preview, webui-patches/0009)
  - tapping a picture opens the viewer at "1 / N"; a swipe left goes to the next picture, a swipe right back, and the
    phone drawer stays shut; the arrow keys page too
  - the composer tray: square tiles inside the composer, no chip background, three in view on phones, scrolls
    sideways, × removes one
  - the Files view opens (screenshot); everything in the message again after a reload
Run:  docs/testing/headless-chrome && python3 docs/testing/attachments/attach.py [shots_dir]
Dev:  python3 docs/testing/attachments/attach.py --serve PORT   (seeded server only, Ctrl-C to stop)
One pass:  GX_ONLY=iphone-dark|iphone-light|desktop-dark python3 docs/testing/attachments/attach.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import fixtures  # noqa: E402

SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ROOT / "state/uitest/shots")
PY = Path.home() / ".hermes/tools/python-3.14.9+20261021-darwin-arm64/bin/python3"
OTHER = ["Roblox research prompt", "Three.js storm demo", "UK housing briefing"]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def seed(state, fx):
    (state / "sessions").mkdir(parents=True)
    (state / "settings.json").write_text(json.dumps({"onboarding_completed": True}))
    now, ids = time.time(), {}
    files = [str(fx / n) for n in ["wide-sunset.png", "IMG_0057.HEIC", "tall-poster.png", "square-logo.png", "clip.mp4",
                                     "trip-budget.pdf", "notes.txt"] if (fx / n).exists()]

    def write(title, msgs, i):
        sid = uuid.uuid4().hex[:12]; ids[title] = sid
        (state / "sessions" / f"{sid}.json").write_text(json.dumps({
            "session_id": sid, "title": title, "workspace": str(state.parent / "home"), "model": "claude-opus-5-5",
            "created_at": now - i * 3600 - 60, "updated_at": now - i * 3600, "pinned": False, "archived": False,
            "messages": msgs, "tool_calls": [], "message_count": len(msgs), "manual_title": True}))

    write("Trip photos", [
        {"role": "user", "content": "Which of these should be the album cover?\n\n[Attached files: " + ", ".join(files) + "]",
         "attachments": files, "timestamp": now - 120},
        {"role": "assistant", "content": f"The wide sunset. I also made a square crop of the HEIC for you:\n\nMEDIA:{fx / 'IMG_0057.HEIC'}\n\nMEDIA:{fx / 'square-logo.png'}",
         "timestamp": now - 60}], 0)
    for i, t in enumerate(OTHER, 1):
        write(t, [{"role": "user", "content": f"Help me with: {t.lower()}", "timestamp": now - i * 3600 - 60},
                  {"role": "assistant", "content": f"Sure, a short plan for {t.lower()}.", "timestamp": now - i * 3600}], i)
    return ids, files


DRIVER = r'''
import json, os, time
BASE, SHOTS, IDS = os.environ["GX_URL"], os.environ["GX_SHOTS"], json.loads(os.environ["GX_IDS"])
FILES = json.loads(os.environ["GX_FILES"])
exec(open(os.environ["GX_HELPERS"]).read())
# a loaded machine can take longer than the harness's 5s per CDP call (navigation, a cold first page load): allow 30s
import browser_harness.helpers as _bh
_bh_cdp = _bh.cdp
def _patient_cdp(method, session_id=None, _response_timeout=30, **params):
    return _bh_cdp(method, session_id, _response_timeout=max(_response_timeout, 30), **params)
_bh.cdp = _patient_cdp
_driver_cdp = cdp
def cdp(method, session_id=None, **params):
    return _patient_cdp(method, session_id, **params)
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)[:700]))
    if not ok: fails.append(what)
def wait(expr, t=8):
    end = time.time() + t
    while time.time() < end:
        try:
            if js("return !!(" + expr + ")"): return True
        except Exception:
            pass  # the page is busy parsing its scripts (a cold cache on a loaded machine): ask again
        time.sleep(0.15)
    return False
def later():
    # the "Allow Tabbie's helper" card can arrive late and sit over the composer: dismiss it
    js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1"); wait("!document.querySelector('#hxHelperConsent')", 4)
def front():
    # keep this tab the visible one: a hidden tab gets no animation frames, and the chat's file tiles are drawn on one
    for t in cdp("Target.getTargets")["targetInfos"]:
        if t["type"] == "page" and t["url"].startswith("chrome://"):
            try: cdp("Target.closeTarget", targetId=t["targetId"])
            except Exception: pass
    cdp("Page.bringToFront"); cdp("Page.setWebLifecycleState", state="active")
def settle(t=40):
    # wait_for_load() gives up when one evaluate takes over 5s, which a cold first load can
    return wait("document.readyState==='complete'", t)
def center(sel, i=0):
    return js("const b=[...document.querySelectorAll(%r)].filter(e=>e.getClientRects().length)[%d]; if(!b) return null; const r=b.getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]" % (sel, i))
def tap(sel, i=0, phone=False):
    # a mouse click by default: CDP touch taps can stall headless Chrome; swipes below use real touch events
    r = center(sel, i)
    if not r: return False
    if phone:
        cdp("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": r[0], "y": r[1]}])
        cdp("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    else:
        for t in ("mousePressed", "mouseReleased"): cdp("Input.dispatchMouseEvent", type=t, x=r[0], y=r[1], button="left", clickCount=1)
    return True
def swipe(x0, x1, y, steps=8):
    cdp("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x0, "y": y}])
    for k in range(1, steps + 1):
        cdp("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{"x": x0 + (x1 - x0) * k / steps, "y": y}]); time.sleep(0.016)
    cdp("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[]); time.sleep(0.5)
ALPHA = "const al=(c)=>{const m=(c.match(/rgba?\\(([^)]+)\\)/)||[])[1]; if(!m) return 0; const p=m.split(/[ ,\\/]+/).filter(Boolean); return p.length>3?parseFloat(p[3]):1};"
MSG = (ALPHA + "const row=document.querySelector('.msg-row[data-role=\"user\"] .hx-files.hx-uploads'); if(!row) return null;"
       "const t=[...row.querySelectorAll('.hx-file')]; const r=row.getBoundingClientRect();"
       "const sq=t.map(e=>{const b=e.getBoundingClientRect(); return Math.abs(b.width-b.height)<1.5}).every(Boolean);"
       "const pics=t.filter(e=>e.dataset.kind==='image'||e.dataset.kind==='video');"
       "const heic=t.find(e=>/heic/i.test(e.dataset.hxPath||'')); const hi=heic&&heic.querySelector('img');"
       "const w=t[0].getBoundingClientRect().width, gap=parseFloat(getComputedStyle(row).columnGap)||0;"
       "return {n:t.length, sq, w, gap, rowW:r.width, inView:(r.width+gap)/(w+gap), scroll:row.scrollWidth>row.clientWidth+2, ox:getComputedStyle(row).overflowX,"
       " bg:Math.max(...pics.map(e=>al(getComputedStyle(e).backgroundColor))), heicW:hi?hi.naturalWidth:-1, heicSrc:hi?hi.getAttribute('src'):null,"
       " right:Math.round(document.querySelector('.msg-row[data-role=\"user\"] .msg-body').getBoundingClientRect().right-r.right)}")
def msg_checks(tag, phone):
    wait("document.querySelectorAll('.hx-uploads .hx-file').length>=%d" % len(FILES), 10)
    wait("(()=>{const i=document.querySelector('.hx-uploads .hx-file[data-hx-path*=\"HEIC\"] img'); return i&&i.complete&&i.naturalWidth>0})()", 10)
    js("document.querySelector('.msg-row[data-role=\"user\"]').scrollIntoView({block:'center'}); return 1"); time.sleep(0.6)
    g = js(MSG)
    check(g and g["n"] == len(FILES) and g["sq"], f"{tag}: the message's {len(FILES)} files are square tiles", g)
    check(g and g["ox"] in ("auto", "scroll") and g["scroll"], f"{tag}: the tiles are one row that scrolls sideways", g)
    check(g and g["bg"] == 0, f"{tag}: no background behind the pictures", g)
    check(g and g["heicW"] > 0, f"{tag}: the HEIC photo in the message shows a picture", g)
    if phone: check(g and 2.85 <= g["inView"] <= 3.4, f"{tag}: three tiles in view on the phone", g)
    else: check(g and 110 <= g["w"] <= 160, f"{tag}: desktop tiles are a fixed size", g)
    a = js("const i=[...document.querySelectorAll('.msg-row:not([data-role=\"user\"]) img.msg-media-img')].find(i=>/heic/i.test(i.getAttribute('src'))); return i?{w:i.naturalWidth, src:i.getAttribute('src')}:null")
    wait("(()=>{const i=[...document.querySelectorAll('.msg-row:not([data-role=\"user\"]) img.msg-media-img')].find(i=>/heic/i.test(i.getAttribute('src'))); return i&&i.naturalWidth>0})()", 10)
    a = js("const i=[...document.querySelectorAll('.msg-row:not([data-role=\"user\"]) img.msg-media-img')].find(i=>/heic/i.test(i.getAttribute('src'))); return i?{w:i.naturalWidth, src:i.getAttribute('src')}:null")
    check(a and a["w"] > 0, f"{tag}: the HEIC in Tabbie's reply shows a picture", a)
def viewer_checks(tag, phone):
    later()
    js("document.querySelector('.msg-row[data-role=\"user\"]').scrollIntoView({block:'center'}); return 1"); time.sleep(0.4)
    tap(".hx-uploads .hx-file[data-kind=\"image\"]"); time.sleep(0.7)
    c = js("const l=document.querySelector('.img-lightbox'); return l?{hx:l.classList.contains('hx-lb'), n:(l.querySelector('.img-lightbox-counter')||{}).textContent||''}:null")
    total = js("return document.querySelectorAll('#messages .msg-media-img, #messages .hx-uploads .hx-file[data-kind=\"image\"] img').length")
    check(c and c["hx"] and c["n"].startswith("1 / "), f"{tag}: a picture opens the viewer at 1 of the chat's pictures", [c, total])
    if phone:
        swipe(330, 90, 460)
        c2 = js("const l=document.querySelector('.img-lightbox'); return {n:l?(l.querySelector('.img-lightbox-counter')||{}).textContent:'closed', drawer:!!document.querySelector('.sidebar.mobile-open')}")
        check(c2["n"].startswith("2 / ") and not c2["drawer"], f"{tag}: a swipe left shows the next picture, the drawer stays shut", c2)
        pshot(f"at-{tag}-3-viewer")
        swipe(100, 360, 460)
        c3 = js("const l=document.querySelector('.img-lightbox'); return {n:l?(l.querySelector('.img-lightbox-counter')||{}).textContent:'closed', drawer:!!document.querySelector('.sidebar.mobile-open')}")
        check(c3["n"].startswith("1 / ") and not c3["drawer"], f"{tag}: a swipe right goes back, still no drawer", c3)
        swipe(10, 300, 460)
        c4 = js("return {drawer:!!document.querySelector('.sidebar.mobile-open'), open:!!document.querySelector('.img-lightbox')}")
        check(not c4["drawer"] and c4["open"], f"{tag}: an edge swipe in the viewer doesn't open the drawer", c4)
    else:
        press_key("ArrowRight"); time.sleep(0.4)
        c2 = js("const l=document.querySelector('.img-lightbox'); return l?(l.querySelector('.img-lightbox-counter')||{}).textContent:'closed'")
        check(c2.startswith("2 / "), f"{tag}: the right arrow key shows the next picture", c2)
        shot(f"at-{tag}-3-viewer")
    press_key("Escape"); time.sleep(0.4)
    check(wait("!document.querySelector('.img-lightbox')", 3), f"{tag}: Escape closes the viewer")
TRAY = (ALPHA + "const s=document.querySelector('#attachTray .hx-tray-strip'); if(!s) return null; const t=[...s.querySelectorAll('.hx-tile')];"
        "const box=document.querySelector('#composerBox').getBoundingClientRect(), r=s.getBoundingClientRect(); const w=t[0].getBoundingClientRect().width, gap=parseFloat(getComputedStyle(s).columnGap)||0;"
        "const heic=t.find(e=>/heic/i.test((e.querySelector('img')||{}).alt||'')); const hi=heic&&heic.querySelector('img');"
        "return {n:t.length, sq:t.every(e=>{const b=e.getBoundingClientRect(); return Math.abs(b.width-b.height)<1.5}), w, inView:(s.clientWidth-20+gap)/(w+gap),"
        " inside:r.left>=box.left-1&&r.right<=box.right+1&&r.top>=box.top-1, bg:Math.max(...t.filter(e=>!e.classList.contains('hx-tile--file')).map(e=>al(getComputedStyle(e).backgroundColor))),"
        " trayBg:al(getComputedStyle(document.querySelector('#attachTray')).backgroundColor), x:t.every(e=>!!e.querySelector('.hx-tile-x')), heicW:hi?hi.naturalWidth:-1, scroll:s.scrollWidth>s.clientWidth+2, left:s.scrollLeft}")
def tray_checks(tag, phone):
    front(); later()
    js("""window.__trayDone=false; (async()=>{const out=[]; for(const p of %s){const r=await fetch('api/media?path='+encodeURIComponent(p)); const b=await r.blob(); out.push(new File([b], p.split('/').pop(), {type:b.type}));}
        S.pendingFiles=out; renderTray(); window.__trayDone=true;})(); return 1""" % json.dumps(FILES))
    wait("window.__trayDone", 10); time.sleep(0.3)
    wait("(()=>{const i=[...document.querySelectorAll('#attachTray img')].find(i=>/heic/i.test(i.alt)); return i&&i.complete&&i.naturalWidth>0})()", 12)
    js("const s=document.querySelector('#attachTray .hx-tray-strip'); s&&s.scrollTo({left:0}); return 1"); time.sleep(0.4)
    g = js(TRAY)
    check(g and g["n"] == len(FILES) and g["sq"] and g["x"], f"{tag}: the tray shows {len(FILES)} square tiles, each with a ×", g)
    check(g and g["inside"] and g["bg"] == 0 and g["trayBg"] == 0, f"{tag}: the tray sits inside the composer glass, no chip backgrounds", g)
    check(g and g["heicW"] > 0, f"{tag}: the HEIC photo in the tray shows a picture", g)
    if phone: check(g and 2.85 <= g["inView"] <= 3.25, f"{tag}: three tray tiles in view on the phone", g)
    (pshot if phone else shot)(f"at-{tag}-1-tray")
    js("const s=document.querySelector('#attachTray .hx-tray-strip'); s.scrollBy({left:400}); return 1"); time.sleep(0.6)
    g2 = js(TRAY)
    check(g2 and g2["scroll"] and g2["left"] > 0, f"{tag}: the tray scrolls sideways", g2)
    js("const s=document.querySelector('#attachTray .hx-tray-strip'); s.scrollTo({left:0}); return 1"); time.sleep(1)
    tap("#attachTray .hx-tile-x"); wait("S.pendingFiles.length===%d" % (len(FILES) - 1), 3); time.sleep(0.3)
    n = js("return [S.pendingFiles.length, document.querySelectorAll('#attachTray .hx-tile').length]")
    check(n == [len(FILES) - 1, len(FILES) - 1], f"{tag}: × removes one file", n)
    js("S.pendingFiles=[]; renderTray(); return 1")
def files_view(tag, phone):
    ok = js("const b=document.querySelector('.hx-files-pill'); if(!b) return false; b.click(); return true")
    time.sleep(1.5)
    g = js("const g=document.querySelector('.hx-fs-grid'); return g?{n:g.querySelectorAll('.hx-fs-tile').length}:null")
    check(ok and g and g["n"] >= 4, f"{tag}: the Files view opens with the chat's pictures", g)
    (pshot if phone else shot)(f"at-{tag}-4-files")
    press_key("Escape"); time.sleep(0.4)
    js("const x=document.querySelector('.hx-fs .hx-as-x, .hx-fs [aria-label=\"Close\"]'); x&&x.click(); return 1"); time.sleep(0.3)

def run(theme, phone=True):
    tag = ("iphone-" if phone else "desktop-") + theme
    try:
        _run(theme, phone, tag)
    except Exception as e:
        check(False, f"{tag}: ran to the end", str(e)[-300:])
    finally:
        try: cdp("Page.close")
        except Exception: pass

def _run(theme, phone, tag):
    new_tab("about:blank"); cdp("Page.bringToFront")
    if phone:
        iphone(); cdp("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    else: cdp("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=2, mobile=False)
    cdp("Page.setWebLifecycleState", state="active")
    goto_url(BASE + "/"); settle(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); settle(); wait("document.querySelector('#msg') && window.__hxAttachTray", 30); time.sleep(2.5)
    js(UNWRAP); spy(); js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1"); time.sleep(0.3)
    sid = IDS["Trip photos"]
    js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(2)
    msg_checks(tag, phone)
    (pshot if phone else shot)(f"at-{tag}-2-message")
    viewer_checks(tag, phone)
    tray_checks(tag, phone)
    files_view(tag, phone)
    goto_url(page_info()["url"]); front(); settle(); wait("document.querySelector('#msg') && window.__hxAttachTray", 30); time.sleep(3); js(UNWRAP); time.sleep(1.5)
    js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")
    if not js("return !!(S.session && S.session.session_id===%r)" % sid):
        js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(2)
    msg_checks(tag + " after reload", phone)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/kanban" not in x and "api/git-info" not in x and "favicon" not in x]
    check(not e, f"{tag}: no page errors", e)

ONLY = os.environ.get("GX_ONLY", "")
for theme, phone in (("dark", True), ("light", True), ("dark", False)):
    if not ONLY or ONLY == ("iphone-" if phone else "desktop-") + theme: run(theme, phone)
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''


def start(tmp, port):
    fx = fixtures.make(Path(tempfile.mkdtemp(prefix="tabbie-attach-fx-", dir="/tmp")))
    (tmp / "home").mkdir()
    ids, files = seed(tmp / "state", fx)
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    log = open(tmp / "server.log", "w")
    srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(PY), "--with-requirements", "requirements.txt", "python", "server.py"],
                           cwd=ROOT / "hermes-webui", env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            urllib.request.urlopen(url + "/", timeout=1); break
        except Exception:
            time.sleep(0.5)
    else:
        srv.terminate()
        sys.exit("test WebUI didn't start: see " + str(tmp / "server.log"))
    return srv, url, ids, files, fx


def stop(srv, tmp, fx):
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(fx, ignore_errors=True)


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-attach-"))
    if "--serve" in sys.argv:
        port = int(sys.argv[sys.argv.index("--serve") + 1])
        srv, url, ids, files, fx = start(tmp, port)
        json.dump({"ids": ids, "files": files}, open(tmp.parent / f"tabbie-attach-{port}.json", "w"))
        print(url, flush=True)
        try:
            srv.wait()
        finally:
            stop(srv, tmp, fx)
        sys.exit(0)
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv, url, ids, files, fx = start(tmp, free_port())
    try:
        henv = dict(os.environ, BU_NAME=os.environ.get("BU_NAME", "headless"), BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
                    GX_URL=url, GX_SHOTS=str(SHOTS), GX_IDS=json.dumps(ids), GX_FILES=json.dumps(files),
                    GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"), TABBIE_UI=url, PYTHONUNBUFFERED="1")
        p = subprocess.Popen(["browser-harness"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=henv)
        p.stdin.write(DRIVER); p.stdin.close()
        lines = []
        for line in p.stdout:  # live, so a stall shows where it stopped
            print(line, end="", flush=True); lines.append(line)
        p.wait()
        ok = any(x.startswith("RESULT ALL PASSED") for x in lines)
    finally:
        stop(srv, tmp, fx)
    sys.exit(0 if ok else 1)
