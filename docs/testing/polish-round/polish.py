"""Acceptance test: the December polish round (confirm dialog, Files button, placeholder, Settings tool pages,
chat-list titles, stop button, model picker names, effort slider, project picker, picture viewer swipes, swipe to reply).

Starts a throwaway WebUI (the same demo chats as tabbie-ui/ui.py, a free 127.0.0.1 port, Tabbie's extensions from
this checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max and on desktop, then stops it.
Phone: the composer only ever says "Ask anything" (after load, after typing and deleting, when upstream sets its own
text); a delete confirm is the Tabbie dialog (the question as its title, pill buttons, no x); Settings > Logs opens the
page itself (no drawer) with a Back button that returns to Settings; the always-newest models read "Opus" with
"Latest" under it and a provider page has no effort control; the slider's gradient end is a true circle around the
thumb with the same gap on every side at every stop; a sideways swipe on a picture pages, an upward fling closes it;
swiping a reply left pins it above the composer, and sending carries a quote of it that shows in the chat; the stop
button is just the square while a reply runs.
Desktop: the Files button shows in a chat but not in Settings or More; no chat-list title is clipped; Add to project
is the glass picker with its title; a message has a Reply button that pins it.
Run:  docs/testing/headless-chrome && python3 docs/testing/polish-round/polish.py [shots_dir]
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("tabbie_ui_test", HERE.parent / "tabbie-ui/ui.py")
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
ROOT, PY = ui.ROOT, ui.PY
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")
# the shared driver helpers (check, J, wait, tap, boot, js_errs), without ui.py's own scenarios
BASE_DRIVER = ui.DRIVER.split("\ndef phone():")[0]

DRIVER = BASE_DRIVER + r'''
_boot0 = boot
def boot(phone):
    _boot0(phone)
    J("const s=document.createElement('style'); s.textContent='#hxHelperConsent{display:none!important}'; document.head.append(s); return 1")
# a touch swipe dispatched in the page: from (x,y) by (dx,dy) in n steps
SWIPE = """const [x,y,dx,dy,n]=%s; const t=document.elementFromPoint(x,y);
const mk=(X,Y)=>new Touch({identifier:1,target:t,clientX:X,clientY:Y});
const ev=(ty,X,Y)=>t.dispatchEvent(new TouchEvent(ty,{bubbles:true,cancelable:true,touches:ty==='touchend'?[]:[mk(X,Y)],changedTouches:[mk(X,Y)]}));
ev('touchstart',x,y); for(let i=1;i<=n;i++) ev('touchmove',x+dx*i/n,y+dy*i/n); ev('touchend',x+dx,y+dy); return t.tagName"""
def swipe(x, y, dx, dy, n=10): return J(SWIPE % json.dumps([x, y, dx, dy, n]))
def slow_swipe(x, y, dx, dy, n=8):
    # one event per call, ~60ms apart, so the gesture has a slow, human speed (no fling)
    J("const t=document.elementFromPoint(%s,%s); window.__sw=t; const mk=(X,Y)=>new Touch({identifier:1,target:t,clientX:X,clientY:Y});"
      "window.__swev=(ty,X,Y)=>t.dispatchEvent(new TouchEvent(ty,{bubbles:true,cancelable:true,touches:ty==='touchend'?[]:[mk(X,Y)],changedTouches:[mk(X,Y)]})); __swev('touchstart',%s,%s); return 1" % (x, y, x, y))
    for i in range(1, n + 1):
        time.sleep(0.06); J("__swev('touchmove',%s,%s); return 1" % (x + dx * i / n, y + dy * i / n))
    time.sleep(0.25); J("__swev('touchend',%s,%s); return 1" % (x + dx, y + dy))
PH = "return document.querySelector('#msg').getAttribute('placeholder')"
def open_chat(name):
    sid = IDS[name]
    J("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 20); time.sleep(1.5)

def phone():
    boot(True); tag = "iphone"
    open_chat("Three.js storm demo")
    # placeholder
    seen = [J(PH)]
    J("const m=document.querySelector('#msg'); m.value='a'; m.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.2); seen.append(J(PH))
    J("const m=document.querySelector('#msg'); m.value=''; m.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.2); seen.append(J(PH))
    J("const m=document.querySelector('#msg'); m.placeholder='Message Tabbie…'; m.setAttribute('placeholder','Message Tabbie…'); return 1"); seen.append(J(PH))
    check(all(p == "Ask anything" for p in seen), f"{tag}: the composer only ever says Ask anything", seen)
    # confirm dialog
    J("window.__dlg=showConfirmDialog({message:'Delete this conversation?', danger:true, confirmLabel:'Delete'}); return 1"); time.sleep(0.8)
    g = J("const d=document.querySelector('#appDialog'); const t=d.querySelector('#appDialogTitle,.app-dialog-title,h2,h3'); const x=d.querySelector('.app-dialog-close,#appDialogClose');"
          "const bs=[...d.querySelectorAll('button')].filter(b=>b.getClientRects().length && b!==x); const r=bs.map(b=>b.getBoundingClientRect());"
          "return {title:t?t.textContent.trim():'', radius:getComputedStyle(d).borderRadius, x:!!x && x.getClientRects().length>0, n:bs.length, row:r.length===2 && Math.abs(r[0].top-r[1].top)<2, pill:bs.every(b=>parseFloat(getComputedStyle(b).borderRadius)>=16), text:d.innerText}")
    check(g["title"] == "Delete this chat?" and g["radius"] == "28px" and not g["x"] and g["row"] and g["pill"] and "can't be undone" in g["text"],
          f"{tag}: the delete confirm is the Tabbie dialog", g)
    pshot("pr-iphone-1-confirm")
    J("const c=[...document.querySelectorAll('#appDialog button')].find(b=>/cancel/i.test(b.textContent)); c&&c.click(); return 1"); time.sleep(0.6)
    # Settings > Logs
    J("switchPanel('settings'); return 1"); wait("_currentPanel==='settings'", 8); time.sleep(0.8)
    J("window.gxOpenToolPage('logs'); return 1"); wait("_currentPanel==='logs'", 8); time.sleep(1.2)
    g = J("const b=[...document.querySelectorAll('.hx-panel-back')].find(e=>e.getClientRects().length); const r=b&&b.getBoundingClientRect();"
          "return {panel:_currentPanel, drawer:!!document.querySelector('.sidebar.mobile-open'), back:!!b, left:r?r.left<80 && r.top<140:false}")
    check(g["panel"] == "logs" and not g["drawer"] and g["back"] and g["left"], f"{tag}: Settings > Logs shows the page with Back top left", g)
    pshot("pr-iphone-2-logs")
    tap(".hx-panel-back"); time.sleep(1)
    check(J("return _currentPanel") == "settings", f"{tag}: Back returns to Settings", J("return _currentPanel"))
    J("switchPanel('chat'); return 1"); time.sleep(0.6); open_chat("Three.js storm demo")
    # model picker
    J("window.hxModelPicker.open(); return 1"); time.sleep(1.2)
    geo = []
    for i in range(4):
        J("const s=[...document.querySelectorAll('.hx-mp-sl-stop')][%d]; s&&s.click(); return 1" % i); time.sleep(0.5)
        geo.append(J("const s=document.querySelector('.hx-mp-slider'); const f=s.querySelector('.hx-mp-sl-fill'), t=s.querySelector('.hx-mp-sl-thumb'); if(!f||!t) return null;"
                     "const a=f.getBoundingClientRect(), b=t.getBoundingClientRect(); return {fh:a.height, top:b.top-a.top, bottom:a.bottom-b.bottom, right:a.right-b.right, fw:a.width}"))
    ok = all(x and abs(x["top"] - x["bottom"]) < 1 and abs(x["right"] - x["top"]) < 1 for x in geo) and geo[0] and abs(geo[0]["fw"] - geo[0]["fh"]) < 1
    check(ok, f"{tag}: the slider's gradient end is a circle with the same gap round the thumb at every stop", geo)
    J("const s=[...document.querySelectorAll('.hx-mp-sl-stop')][0]; s&&s.click(); return 1"); time.sleep(0.3)
    J("const p=document.querySelector('.hx-mp-prov[data-provider=anthropic]'); p&&p.click(); return 1"); time.sleep(0.8)
    g = J("return {names:[...document.querySelectorAll('.hx-mp-model .hx-mp-name')].map(e=>e.textContent), descs:[...document.querySelectorAll('.hx-mp-model .hx-mp-desc')].map(e=>e.textContent), effort:!!document.querySelector('.hx-mp-root.is-open .hx-mp-eff, .hx-mp-root.is-open [data-effort]')}")
    check(g["names"] and "Opus" in g["names"] and not any(n.endswith("Latest") for n in g["names"]) and "Latest" in g["descs"] and not g["effort"],
          f"{tag}: the Anthropic page says Opus (Latest underneath) and has no effort control", g)
    pshot("pr-iphone-3-picker")
    J("window.hxModelPicker.close ? window.hxModelPicker.close() : document.querySelector('.hx-mp-done').click(); return 1"); time.sleep(0.6)
    # picture viewer
    J("""const mk=(c)=>{const cv=document.createElement('canvas');cv.width=400;cv.height=300;const x=cv.getContext('2d');x.fillStyle=c;x.fillRect(0,0,400,300);return cv.toDataURL('image/png')};
const box=document.createElement('div');box.style.cssText='display:flex;gap:6px;padding:8px';['#3054FD','#E06BFF','#FFBA82'].forEach(c=>{const im=new Image();im.src=mk(c);im.className='msg-media-img';im.style.width='90px';box.append(im)});
document.querySelector('#msgInner').append(box); box.scrollIntoView(); return 1"""); time.sleep(0.6)
    J("_openImgLightbox(document.querySelectorAll('#msgInner .msg-media-img')[0]); return 1"); time.sleep(1)
    J("const lb=document.querySelector('.img-lightbox'); window.__lb=lb; return 1")
    i0 = J("return document.querySelector('.img-lightbox')._navIndex")
    swipe(300, 460, -200, 6); time.sleep(1)
    i1 = J("return document.querySelector('.img-lightbox') && document.querySelector('.img-lightbox')._navIndex")
    check(i0 == 0 and i1 == 1, f"{tag}: a sideways swipe pages to the next picture", [i0, i1])
    slow_swipe(215, 470, 30, 40); time.sleep(0.8)
    check(bool(J("return document.querySelector('.img-lightbox') && document.querySelector('.img-lightbox').isConnected")), f"{tag}: a small drag springs back")
    swipe(215, 470, 60, -300, 6); time.sleep(1.2)
    check(not J("return !!(window.__lb && window.__lb.isConnected && getComputedStyle(window.__lb).display!=='none')"), f"{tag}: an upward diagonal fling closes it")
    # stop button
    J("S.busy=true; S.activeStreamId='x'; try{updateSendBtn()}catch(e){}; return 1"); time.sleep(0.6)
    g = J("const b=document.querySelector('#btnSend'); return {stop:b.classList.contains('stop'), before:getComputedStyle(b,'::before').content, after:getComputedStyle(b,'::after').width}")
    check(g["stop"] and g["before"] in ("none", "normal") and g["after"] == "13px", f"{tag}: while a reply runs, only the stop square shows", g)
    J("S.busy=false; S.activeStreamId=null; try{updateSendBtn()}catch(e){}; return 1")
    # swipe to reply
    r = J("const s=[...document.querySelectorAll('#msgInner .assistant-segment, #msgInner .msg-row')].filter(e=>/short plan/.test(e.innerText) && !e.querySelector('.tb-quote') && !e.closest('.tb-quote')).pop(); s.scrollIntoView({block:'center'}); const b=s.getBoundingClientRect(); return [b.left+b.width*0.7, b.top+Math.min(b.height/2,20)]")
    time.sleep(0.4)
    swipe(r[0], r[1], -110, 4)
    time.sleep(0.6)
    g = J("const c=document.getElementById('tbReply'); return c?{txt:c.innerText, above:c.getBoundingClientRect().bottom<=document.querySelector('#composerBox').getBoundingClientRect().top+1, drawer:!!document.querySelector('.sidebar.mobile-open')}:null")
    check(g and "Replying to Tabbie" in g["txt"] and "short plan" in g["txt"] and g["above"] and not g["drawer"], f"{tag}: swiping a reply left pins it above the composer", g)
    pshot("pr-iphone-4-reply-chip")
    J("const m=document.querySelector('#msg'); m.value='which one is better?'; m.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.3)
    J("send(); return 1"); time.sleep(4)
    sent = J("return S.messages.filter(m=>m.role==='user').map(m=>String(m.content)).pop()")
    check(sent.startswith("↩ Replying to Tabbie's earlier message: \"Sure, a short plan") and sent.endswith("which one is better?") and len(J("return S.messages")) >= 3,
          f"{tag}: the sent message carries the quote and the chat history stays", sent[:200])
    g = J("const q=[...document.querySelectorAll('.tb-quote')].pop(); return {chip:!!document.getElementById('tbReply'), quote:q?q.innerText:null}")
    check(not g["chip"] and g["quote"] and "short plan" in g["quote"], f"{tag}: after sending, the chip goes and the message shows the quote", g)
    e = js_errs(); check(not e, f"{tag}: no JS errors", e)
    cdp("Page.close")

def desktop():
    boot(False); tag = "desktop"
    open_chat("Compare Ram 1500 and 2500")
    FB = "const b=document.querySelector('.hx-files-pill'); return !!b && b.getClientRects().length>0 && getComputedStyle(b).visibility!=='hidden' && getComputedStyle(b).opacity!=='0'"
    shown = {"chat": J(FB)}
    J("switchPanel('settings'); return 1"); time.sleep(1.2); shown["settings"] = J(FB)
    J("window.gxOpenToolPage('memory'); return 1"); time.sleep(1.2); shown["memory"] = J(FB)
    J("switchPanel('chat'); window.hxMore && window.hxMore.open(); return 1"); time.sleep(1.2); shown["more"] = J(FB)
    J("window.hxMore && window.hxMore.close(); return 1"); time.sleep(1); open_chat("Compare Ram 1500 and 2500"); shown["chat again"] = J(FB)
    check(shown == {"chat": True, "settings": False, "memory": False, "more": False, "chat again": True}, f"{tag}: the Files button shows only in a chat", shown)
    g = J("return [...document.querySelectorAll('.session-item .session-title')].filter(t=>t.getClientRects().length).map(t=>{const r=t.getBoundingClientRect(); let p=t.parentElement, c=false; while(p && !p.classList.contains('session-item')){const q=p.getBoundingClientRect(); const o=getComputedStyle(p).overflow; if(o!=='visible' && (r.top<q.top-0.5||r.bottom>q.bottom+0.5)) c=true; p=p.parentElement} const q=p.getBoundingClientRect(); if(r.top<q.top-0.5||r.bottom>q.bottom+0.5) c=true; return c?t.textContent:null}).filter(Boolean)")
    check(g == [], f"{tag}: no chat-list title is clipped", g)
    J("_showProjectPicker(S.session, document.querySelector('.session-item')); return 1"); time.sleep(0.8)
    g = J("const p=document.querySelector('.project-picker'); return p?{title:getComputedStyle(p,'::before').content, radius:getComputedStyle(p).borderRadius, rows:p.querySelectorAll('.project-picker-item').length}:null")
    check(g and "Add to project" in g["title"] and g["radius"] == "18px" and g["rows"] >= 1, f"{tag}: Add to project is the glass picker with its title", g)
    shot("pr-desktop-1-project-picker")
    J("document.querySelectorAll('.project-picker').forEach(p=>p.remove()); return 1")
    g = J("const b=[...document.querySelectorAll('.tb-reply-btn')].pop(); if(!b) return null; b.click(); const c=document.getElementById('tbReply'); return c?c.innerText:''")
    check(g and "Replying to" in g, f"{tag}: a message's Reply button pins it", g)
    J("window.tbReply && window.tbReply.clear(); return 1")
    e = js_errs(); check(not e, f"{tag}: no JS errors", e)
    cdp("Page.close")

ONLY = os.environ.get("GX_ONLY", "")
if ONLY in ("", "phone"): phone()
if ONLY in ("", "desktop"): desktop()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-polish-"))
    (tmp / "home").mkdir()
    ids = ui.seed(tmp / "state")
    port = ui.free_port()
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    url = os.environ.get("GX_URL_OVERRIDE")
    srv = None
    if not url:
        log = open(tmp / "server.log", "w")
        srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(PY), "--with-requirements", "requirements.txt", "python", "server.py"],
                               cwd=ROOT / "hermes-webui", env=env, stdout=log, stderr=subprocess.STDOUT)
        url = f"http://127.0.0.1:{port}"
    else:
        ids = json.loads(os.environ["GX_IDS_OVERRIDE"])
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(url + "/", timeout=1); break
            except Exception:
                time.sleep(0.5)
        else:
            sys.exit("test WebUI didn't start: see " + str(tmp / "server.log"))
        henv = dict(os.environ, BU_NAME=os.environ.get("BU_NAME", "headless"), BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
                    GX_URL=url, GX_SHOTS=str(SHOTS), GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"),
                    TABBIE_UI=url)
        out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=henv, capture_output=True, timeout=900)
        print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
        ok = "RESULT ALL PASSED" in out.stdout
    finally:
        if srv:
            srv.terminate()
            try:
                srv.wait(10)
            except subprocess.TimeoutExpired:
                srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)
