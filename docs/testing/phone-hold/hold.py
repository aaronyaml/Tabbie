"""Acceptance test: hold a chat in the phone drawer for a blurred peek with its actions; the drawer is glass.

Starts a throwaway WebUI (temp HOME and state, demo chats, a free 127.0.0.1 port, Tabbie's extensions from this
checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max (dark and light), then stops it.
Checks: no Recents heading or its ⋯, no ⋯ on chat rows; the drawer has no edge line and its glass blurs most at the
left; holding a row blurs the screen, shows a preview card (title, last messages) and the menu (day, Pin, Rename,
Add to project, Archive, Duplicate, Delete: no share, copy link or export); Pin works; tapping outside closes it; tapping the card
opens the chat; Rename starts renaming; reload keeps it; desktop has no Recents heading, keeps its row ⋯ and plain menu.
Run:  docs/testing/headless-chrome && python3 docs/testing/phone-hold/hold.py [shots_dir]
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

ROOT = Path(__file__).resolve().parents[3]
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")
PY = Path.home() / ".hermes/tools/python-3.14.9+20261021-darwin-arm64/bin/python3"
TITLES = ["Roblox research prompt", "Show scenic trip images", "Three.js storm demo", "Rewrite storm scene prompt",
          "Compare Ram 1500 and 2500", "Florida Keys roadtrip cost", "Best curved gaming monitor", "UK housing briefing"]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def seed(state):
    (state / "sessions").mkdir(parents=True)
    (state / "settings.json").write_text(json.dumps({"onboarding_completed": True}))
    now, ids = time.time(), {}
    for i, t in enumerate(TITLES):
        sid = uuid.uuid4().hex[:12]; ids[t] = sid
        back = 86400 if i == 1 else 0  # "Show scenic trip images" is from yesterday
        msgs = [{"role": "user", "content": f"Help me with: {t.lower()}", "timestamp": now - i * 3600 - 60 - back},
                {"role": "assistant", "content": f"Sure, a short plan for {t.lower()}.", "timestamp": now - i * 3600 - back}]
        (state / "sessions" / f"{sid}.json").write_text(json.dumps({
            "session_id": sid, "title": t, "workspace": str(state.parent / "home"), "model": "claude-opus-5-5",
            "created_at": now - i * 3600 - 60 - (86400 if i == 1 else 0), "updated_at": now - i * 3600 - (86400 if i == 1 else 0), "last_message_at": now - i * 3600 - (86400 if i == 1 else 0), "pinned": False, "archived": False,
            "messages": msgs, "tool_calls": [], "message_count": 2, "manual_title": True}))
    return ids


DRIVER = r'''
import json, os, time
BASE, SHOTS, IDS = os.environ["GX_URL"], os.environ["GX_SHOTS"], json.loads(os.environ["GX_IDS"])
exec(open(os.environ["GX_HELPERS"]).read())
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)[:600]))
    if not ok: fails.append(what)
def wait(expr, t=6):
    end = time.time() + t
    while time.time() < end:
        if js("return !!(" + expr + ")"): return True
        time.sleep(0.15)
    return False
def later(): js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")
def vis(sel): return js("const e=document.querySelector(%r); return !!e && e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none'" % sel)
def rect(sel): return js("const r=document.querySelector(%r).getBoundingClientRect(); return {l:r.left,t:r.top,w:r.width,h:r.height,b:r.bottom,r:r.right}" % sel)
ROW = "#sessionList .session-item[data-sid=%r]"
TOUCH = """const el=document.querySelector(%r); const r=el.getBoundingClientRect(); const x=r.left+60,y=r.top+r.height/2;
const t=el.querySelector('.session-title')||el; const T=new Touch({identifier:7,target:t,clientX:x,clientY:y,pageX:x,pageY:y});
t.dispatchEvent(new TouchEvent('touchstart',{bubbles:true,cancelable:true,touches:[T],targetTouches:[T],changedTouches:[T]})); window.__gxT=[t,T]; return 1"""
def hold(sid, ms=700):
    # a long press as the phone sends it (CDP touch input stalls in headless Chrome, so the touch events are dispatched in the page)
    js(TOUCH % (ROW % sid)); time.sleep(ms / 1000)
    js("const [t,T]=window.__gxT; t.dispatchEvent(new TouchEvent('touchend',{bubbles:true,cancelable:true,touches:[],targetTouches:[],changedTouches:[T]})); return 1")
    time.sleep(0.5)
def tap(x, y):
    js("const e=document.elementFromPoint(%d,%d); e&&e.click(); return 1" % (x, y)); time.sleep(0.5)
def items(): return js("return [...document.querySelectorAll('.session-action-menu.gx-hold .session-action-opt')].filter(e=>e.getClientRects().length).map(e=>e.querySelector('.ws-opt-name').textContent.trim())")
NOANIM = "const st=document.createElement('style'); st.textContent='html aside.sidebar.sidebar{transition:none!important}'; document.head.appendChild(st); return 1"
def open_drawer():
    # headless Chrome runs the slide-in slowly: no transition, and wait until the drawer is fully in
    js(NOANIM)
    js("document.querySelector('#btnHamburger').click(); return 1"); wait("document.querySelector('.sidebar.mobile-open') && document.querySelector('aside.sidebar').getBoundingClientRect().left===0", 5); time.sleep(0.5)

def run(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); cdp("Page.bringToFront"); iphone()
    cdp("Page.setWebLifecycleState", state="active")
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    js(UNWRAP); spy(); later(); time.sleep(0.4)
    sid = IDS["Three.js storm demo"]
    js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(1)
    open_drawer()
    check(not vis(".sidebar .hx-side-rec"), f"{tag}: no Recents heading (nor its ⋯)")
    check(js("return [...document.querySelectorAll('#sessionList .session-item .session-actions-trigger, #sessionList .session-item > .session-actions')].every(e=>!e.getClientRects().length)"), f"{tag}: chat rows have no ⋯ button")
    more, first = rect(".hx-side-top [data-act=more]"), rect("#sessionList .session-item")
    check(0 < first["t"] - more["b"] < 60, f"{tag}: the chats start right under More", [more, first])
    sb = js("const s=getComputedStyle(document.querySelector('aside.sidebar')); return [s.boxShadow, s.borderRightWidth, s.backgroundColor]")
    check(sb[0] == "none" and sb[1] in ("0px",) and sb[2] in ("rgba(0, 0, 0, 0)", "transparent"), f"{tag}: the drawer has no edge line or shadow, and is see-through", sb)
    blur = js("return [...document.querySelectorAll('aside.sidebar > .gx-drawer-glass > i')].map(i=>parseFloat((getComputedStyle(i).backdropFilter||getComputedStyle(i).webkitBackdropFilter).match(/blur\\(([\\d.]+)px/)[1]))")
    check(len(blur) == 5 and blur == sorted(blur) and blur[-1] >= 30, f"{tag}: the drawer glass stacks blur layers, strongest one masked furthest left", blur)
    masks = js("return [...document.querySelectorAll('aside.sidebar > .gx-drawer-glass > i')].map(i=>getComputedStyle(i).maskImage||getComputedStyle(i).webkitMaskImage)")
    check(all("to left" in m or "linear-gradient" in m for m in masks), f"{tag}: each blur layer fades out towards the right", masks)
    g = rect("aside.sidebar > .gx-drawer-glass"); s = rect("aside.sidebar")
    check(abs(g["w"] - s["w"]) < 1 and abs(g["h"] - s["h"]) < 1, f"{tag}: the glass fills the drawer", [g, s])
    hit = js("const r=document.querySelector(%r).getBoundingClientRect(); const e=document.elementFromPoint(r.left+40,r.top+r.height/2); return !!e && !!e.closest('.session-item')" % (ROW % sid))
    check(hit, f"{tag}: rows stay tappable above the glass")
    pshot(f"ph-{tag}-1-drawer")
    # hold a chat
    hold(sid)
    check(wait("document.querySelector('.session-action-menu.gx-hold')", 3), f"{tag}: holding a chat opens its menu")
    time.sleep(0.6)
    check(vis(".gx-hold-bg") and js("return /blur/.test(getComputedStyle(document.querySelector('.gx-hold-bg')).backdropFilter)"), f"{tag}: the screen behind blurs")
    check(wait("document.querySelector('.gx-hold-card .gx-hold-m')", 4), f"{tag}: the preview card shows the chat's messages")
    card = js("return [document.querySelector('.gx-hold-title').textContent, [...document.querySelectorAll('.gx-hold-m')].map(m=>m.className+':'+m.textContent)]")
    check(card[0] == "Three.js storm demo" and any("is-user" in m and "storm" in m for m in card[1]) and any("is-assistant" in m for m in card[1]), f"{tag}: card has the title and last messages", card)
    check(js("return document.querySelector('.gx-hold-day').textContent") == "Today", f"{tag}: the menu says the chat's day")
    its = items()
    check(its == ["Pin", "Rename", "Add to project", "Archive", "Duplicate", "Delete"], f"{tag}: menu is Pin, Rename, Add to project, Archive, Duplicate, Delete", its)
    c, m = rect(".gx-hold-card"), rect(".session-action-menu.gx-hold")
    check(m["t"] > c["b"] and m["t"] - c["b"] < 30 and m["b"] <= 932 - 34 and c["t"] >= 59, f"{tag}: card on top, menu right under it, both inside the safe area", [c, m])
    check(js("const m=document.querySelector('.session-action-menu.gx-hold'); const b=document.querySelector('.gx-hold-bg'); return +getComputedStyle(m).zIndex > +getComputedStyle(b).zIndex && +getComputedStyle(b).zIndex > +getComputedStyle(document.querySelector('aside.sidebar')).zIndex"), f"{tag}: menu and card sit over the blur, the blur over the drawer")
    check(js("return getComputedStyle([...document.querySelectorAll('.session-action-menu.gx-hold .session-action-opt')].pop()).color").startswith("rgb(2"), f"{tag}: Delete is red")
    check(js("return !!document.querySelector('.session-action-menu.gx-hold')"), f"{tag}: lifting the finger keeps the menu open")
    pshot(f"ph-{tag}-2-hold")
    # nothing the phone doesn't need: no More fold, no share / copy link / export
    check(not js("return !!document.querySelector('.gx-hold-more')") and not any(w in " ".join(its).lower() for w in ("share", "link", "export")), f"{tag}: no More fold, no share, copy link or export", its)
    # tap outside closes
    tap(400, 70)
    check(wait("!document.querySelector('.session-action-menu') && !document.querySelector('.gx-hold-bg')", 3), f"{tag}: tapping outside closes it all")
    check(js("return !!document.querySelector('.sidebar.mobile-open')"), f"{tag}: the drawer is still open after")
    # Pin
    other = IDS["Compare Ram 1500 and 2500"]
    hold(other); wait("document.querySelector('.session-action-menu.gx-hold')", 3); time.sleep(0.4)
    check(js("return document.querySelector('.gx-hold-day').textContent") == "Today", f"{tag}: day label for a chat from today")
    y = IDS["Show scenic trip images"]
    js("document.querySelector('.gx-hold-bg').click(); return 1"); time.sleep(0.5)
    hold(y); wait("document.querySelector('.session-action-menu.gx-hold')", 3); time.sleep(0.4)
    check(js("return document.querySelector('.gx-hold-day').textContent") == "Yesterday", f"{tag}: a chat from yesterday says Yesterday", js("return document.querySelector('.gx-hold-day') && document.querySelector('.gx-hold-day').textContent"))
    js("[...document.querySelectorAll('.session-action-menu.gx-hold .session-action-opt')].find(e=>e.textContent.trim()==='Pin').click(); return 1")
    check(wait("!document.querySelector('.gx-hold-bg')", 3), f"{tag}: picking an action closes the peek")
    check(wait("(_allSessions||[]).find(s=>s.session_id===%r).pinned" % y, 5), f"{tag}: Pin pins the chat")
    time.sleep(0.6)
    hold(y); wait("document.querySelector('.session-action-menu.gx-hold')", 3); time.sleep(0.4)
    check(items()[0] == "Unpin", f"{tag}: a pinned chat offers Unpin", items())
    js("[...document.querySelectorAll('.session-action-menu.gx-hold .session-action-opt')].find(e=>e.textContent.trim()==='Unpin').click(); return 1"); time.sleep(0.8)
    # Rename
    hold(other); wait("document.querySelector('.session-action-menu.gx-hold')", 3); time.sleep(0.4)
    js("[...document.querySelectorAll('.session-action-menu.gx-hold .session-action-opt')].find(e=>e.textContent.trim()==='Rename').click(); return 1")
    check(wait("document.querySelector('#sessionList .session-title-input')", 3), f"{tag}: Rename starts renaming the row")
    js("const i=document.querySelector('#sessionList .session-title-input'); i&&i.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.5)
    # the card opens the chat
    hold(other); wait("document.querySelector('.gx-hold-card.is-in')", 3); time.sleep(0.5)
    js("document.querySelector('.gx-hold-card').click(); return 1")
    check(wait("S.session && S.session.session_id===%r && !document.querySelector('.gx-hold-bg') && !document.querySelector('.session-action-menu')" % other, 6), f"{tag}: tapping the card opens that chat")
    check(wait("!document.querySelector('.sidebar.mobile-open')", 4), f"{tag}: and closes the drawer")
    # reload
    reload(4); js(UNWRAP); later(); time.sleep(1)
    open_drawer()
    check(not vis(".sidebar .hx-side-rec") and js("return document.querySelectorAll('aside.sidebar > .gx-drawer-glass').length") == 1, f"{tag}: after reload: no Recents, one glass layer")
    hold(sid); check(wait("document.querySelector('.session-action-menu.gx-hold') && document.querySelector('.gx-hold-bg')", 3), f"{tag}: after reload holding still opens the peek")
    js("document.querySelector('.gx-hold-bg').click(); return 1"); time.sleep(0.4)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

def desk():
    new_tab("about:blank"); cdp("Page.bringToFront")
    cdp("Emulation.setDeviceMetricsOverride", width=1400, height=900, deviceScaleFactor=1, mobile=False)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('.hx-side-top')", 15); time.sleep(2)
    check(not vis(".sidebar .hx-side-rec"), "desktop: no Recents heading (the sidebar matches the phone drawer)")
    sid = IDS["Three.js storm demo"]
    wait("document.querySelector(%r)" % (ROW % sid), 10)
    js("const r=document.querySelector(%r); r.dispatchEvent(new MouseEvent('mouseover',{bubbles:true})); r.querySelector('.session-actions-trigger').click(); return 1" % (ROW % sid)); time.sleep(0.5)
    check(js("return !!document.querySelector('.session-action-menu') && !document.querySelector('.session-action-menu.gx-hold') && !document.querySelector('.gx-hold-bg')"), "desktop: the row ⋯ opens the plain menu, no peek")
    check(js("return !document.querySelector('aside.sidebar > .gx-drawer-glass') || getComputedStyle(document.querySelector('aside.sidebar > .gx-drawer-glass')).position!=='absolute' || getComputedStyle(document.querySelector('aside.sidebar')).backgroundColor!=='rgba(0, 0, 0, 0)'"), "desktop: sidebar stays solid")
    cdp("Page.close")

for f in (lambda: run("dark"), lambda: run("light"), desk):
    try:
        f()
    except Exception as ex:
        check(False, "run crashed", repr(ex)[:300])
        try: cdp("Page.close")
        except Exception: pass
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-phone-hold-"))
    (tmp / "home").mkdir()
    ids = seed(tmp / "state")
    port = free_port()
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    log = open(tmp / "server.log", "w")
    srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(PY), "--with-requirements", "requirements.txt", "python", "server.py"],
                           cwd=ROOT / "hermes-webui", env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                urllib.request.urlopen(url + "/", timeout=1); break
            except Exception:
                time.sleep(0.5)
        else:
            sys.exit("test WebUI didn't start: see " + str(tmp / "server.log"))
        henv = dict(os.environ, BU_NAME=os.environ.get("BU_NAME", "headless"), BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
                    GX_URL=url, GX_SHOTS=str(SHOTS), GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"),
                    TABBIE_UI=url)
        out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=henv, capture_output=True, timeout=600)
        print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
        ok = "RESULT ALL PASSED" in out.stdout
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)
