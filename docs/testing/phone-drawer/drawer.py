"""Acceptance test: the phone drawer is Home / Projects / More (no Tabbie brand row), and More is a page of tiles.

Starts a throwaway WebUI (temp HOME and state, demo chats, a free 127.0.0.1 port, Tabbie's extensions from this
checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max (dark and light), then stops it.
Checks: drawer rows are exactly Home, Projects, More, then straight to the chats (no project list, no Recents heading); Home starts a new chat; More opens a full-screen page of
two-column tiles (Motion, Scheduled, Connections, then the other panels) with a menu button (drawer opens on top),
a settings gear and a search bar; tiles open their page; picking a chat leaves More; reload keeps it; desktop
keeps its full sidebar.
Run:  docs/testing/headless-chrome && python3 docs/testing/phone-drawer/drawer.py [shots_dir]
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
        msgs = [{"role": "user", "content": f"Help me with: {t.lower()}", "timestamp": now - i * 3600 - 60},
                {"role": "assistant", "content": f"Sure, a short plan for {t.lower()}.", "timestamp": now - i * 3600}]
        (state / "sessions" / f"{sid}.json").write_text(json.dumps({
            "session_id": sid, "title": t, "workspace": str(state.parent / "home"), "model": "claude-opus-5-5",
            "created_at": now - i * 3600 - 60, "updated_at": now - i * 3600, "pinned": False, "archived": False,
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
def vis(sel): return js("const e=document.querySelector(%r); return !!e && e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden'" % sel)
def rect(sel): return js("const r=document.querySelector(%r).getBoundingClientRect(); return {l:r.left,t:r.top,w:r.width,h:r.height,b:r.bottom,r:r.right}" % sel)
def img(sel, pseudo=None): return js("return getComputedStyle(document.querySelector(%r)%s).backgroundImage" % (sel, ", '%s'" % pseudo if pseudo else ""))
def bg(sel, pseudo=None): return js("return getComputedStyle(document.querySelector(%r)%s).backgroundColor" % (sel, ", '%s'" % pseudo if pseudo else ""))
CLEAR = ("transparent", "rgba(0, 0, 0, 0)")
def typed(text):
    js("const e=document.querySelector('#msg'); e.value=%r; e.dispatchEvent(new Event('input',{bubbles:true})); return 1" % text); time.sleep(0.6)

def run(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); cdp("Page.bringToFront"); iphone()
    cdp("Page.setWebLifecycleState", state="active")
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    js(UNWRAP); spy(); later(); time.sleep(0.4)
    # open a chat first, so Home has something to leave
    sid = IDS["Three.js storm demo"]
    js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(1)
    js("document.querySelector('#btnHamburger').click(); return 1"); wait("document.querySelector('.sidebar.mobile-open')", 4); time.sleep(0.8)
    rows = js("return [...document.querySelectorAll('.hx-side-top .hx-side-row')].filter(b=>b.getClientRects().length).map(b=>b.textContent.trim())")
    check(rows == ["Home", "Projects", "More"], f"{tag}: drawer top is just Home, Projects, More", rows)
    check(not vis(".sidebar .hx-side-brand"), f"{tag}: no Tabbie brand row at the top of the drawer")
    top = rect(".hx-side-top [data-act=home]")
    check(top["t"] < 90, f"{tag}: Home is the first thing in the drawer", top)
    check(js("return getComputedStyle(document.querySelector('.hx-side-top [data-act=more]')).fontSize") == "21px", f"{tag}: the rows keep the big drawer size")
    projs = js("return [...document.querySelectorAll('.sidebar .hx-proj-row, .sidebar [data-act=newproj], .sidebar .hx-side-h')].filter(e=>e.getClientRects().length).map(e=>e.textContent.trim().slice(0,20))")
    check(projs == [], f"{tag}: no project list, New project or Recents heading in the drawer", projs)
    rec, more = rect("#sessionList .session-item"), rect(".hx-side-top [data-act=more]")
    check(0 < rec["t"] - more["b"] < 80, f"{tag}: the chats start right under More", [more, rec])
    check(js("return [...document.querySelectorAll('#sessionList .session-item')].filter(e=>e.getClientRects().length).length") >= 3, f"{tag}: chat history still lists the chats")
    pshot(f"pd-{tag}-1-drawer")
    # Home: a new chat, drawer closes
    js("document.querySelector('.hx-side-top [data-act=home]').click(); return 1")
    check(wait("!S.session || !S.session.messages || !S.session.messages.length", 6) and wait("getComputedStyle(document.querySelector('#emptyState')).display!=='none'", 5),
          f"{tag}: Home starts a new chat", js("return S.session && S.session.session_id"))
    check(wait("!document.querySelector('.sidebar.mobile-open')", 4), f"{tag}: Home closes the drawer")
    time.sleep(0.6)
    # More: the tile page
    js("document.querySelector('#btnHamburger').click(); return 1"); wait("document.querySelector('.sidebar.mobile-open')", 4); time.sleep(0.6)
    js("document.querySelector('.hx-side-top [data-act=more]').click(); return 1")
    check(wait("document.documentElement.classList.contains('hx-more-open')", 4) and wait("!document.querySelector('.sidebar.mobile-open')", 4), f"{tag}: More opens its page and the drawer closes")
    time.sleep(0.6)
    m = rect("#hxMore")
    check(m["w"] >= 429 and m["h"] >= 900, f"{tag}: More covers the screen", m)
    tiles = js("return [...document.querySelectorAll('#hxMore .hx-more-tile .hx-more-tl')].map(t=>t.textContent)")
    check(tiles[:3] == ["Motion", "Scheduled", "Connections"] or tiles[:2] == ["Scheduled", "Connections"], f"{tag}: tiles start Motion, Scheduled, Connections", tiles)
    check(len(tiles) >= 4, f"{tag}: other panels (Skills, Memory, …) are tiles too", tiles)
    a, b = rect("#hxMore .hx-more-tile:nth-child(1)"), rect("#hxMore .hx-more-tile:nth-child(2)")
    check(abs(a["t"] - b["t"]) < 1 and b["l"] > a["r"] and abs(a["w"] - b["w"]) < 1, f"{tag}: tiles sit two to a row", [a, b])
    check(js("const s=getComputedStyle(document.querySelector('#hxMore .hx-more-ti')); return s.color!==s.backgroundColor && s.backgroundColor!=='rgba(0, 0, 0, 0)'"), f"{tag}: each tile icon wears a Tabbie tint")
    check(vis("#hxMore [data-more=menu]") and vis("#hxMore [data-more=settings]") and vis("#hxMore .hx-more-search"), f"{tag}: menu, settings and search are on the page")
    srch = rect("#hxMore .hx-more-search")
    check(srch["b"] <= 932 and srch["b"] > 800, f"{tag}: search bar sits at the bottom", srch)
    # what scrolls under the search bar is blurred (frosted glass reaching the screen's bottom edge), not cut off by a solid fade
    js("document.getElementById('hxMore').scrollTop = 0; return 1"); time.sleep(0.2)
    foot = rect("#hxMore .hx-more-foot")
    check(abs(foot["b"] - 932) < 2 and foot["t"] < srch["t"] - 20, f"{tag}: the glass behind search runs from above the bar to the screen bottom", [foot, srch])
    blurs = js("return [...document.querySelectorAll('#hxMore .hx-more-glass > i')].map(i=>{const s=getComputedStyle(i);return s.backdropFilter||s.webkitBackdropFilter})")
    check(len(blurs) == 4 and all("blur" in b for b in blurs), f"{tag}: stacked blur layers sit behind the search bar", blurs)
    check(js("return getComputedStyle(document.querySelector('#hxMore .hx-more-search')).boxShadow.indexOf('-22px')<0"), f"{tag}: no solid fade box above the bar")
    under = js("const r=document.querySelector('#hxMore .hx-more-foot').getBoundingClientRect();return [...document.querySelectorAll('#hxMore .hx-more-tile')].some(t=>{const q=t.getBoundingClientRect();return q.bottom>r.top&&q.top<r.bottom})")
    tall = js("const t=[...document.querySelectorAll('#hxMore .hx-more-tile')].pop().getBoundingClientRect(); const f=document.querySelector('#hxMore .hx-more-foot').getBoundingClientRect(); return t.bottom+document.querySelector('#hxMore').scrollTop>f.top")
    check(under or not tall, f"{tag}: tiles scroll under the glass (when there are enough to reach it)")
    pshot(f"pd-{tag}-2b-search-glass")
    js("const m=document.getElementById('hxMore'); m.scrollTop = m.scrollHeight; return 1"); time.sleep(0.2)
    s2, f2 = rect("#hxMore .hx-more-search"), rect("#hxMore .hx-more-foot")
    last = js("const t=[...document.querySelectorAll('#hxMore .hx-more-tile')].pop().getBoundingClientRect();return t.bottom")
    check(last <= s2["t"] and abs(f2["b"] - 932) < 2, f"{tag}: scrolled to the end, the last tile clears the search bar", [last, s2, f2])
    js("document.getElementById('hxMore').scrollTop = 0; return 1")
    check(wait("document.querySelector('.hx-side-top [data-act=more]').classList.contains('is-on')", 3), f"{tag}: the drawer marks More as where you are", js("return [document.querySelectorAll('.hx-side-top').length, document.querySelector('.hx-side-top [data-act=more]').className, document.documentElement.classList.contains('hx-more-open')]"))
    pshot(f"pd-{tag}-2-more")
    # menu opens the drawer over More
    js("document.querySelector('#hxMore [data-more=menu]').click(); return 1")
    check(wait("document.querySelector('.sidebar.mobile-open')", 4), f"{tag}: More's menu button opens the drawer")
    time.sleep(0.5)
    HIT = "(()=>{const b=document.querySelector('.hx-side-top [data-act=home]'); if(!b) return false; const r=b.getBoundingClientRect(); const e=document.elementFromPoint(r.left+30,r.top+r.height/2); return !!e && !!e.closest('.sidebar');})()"
    check(wait(HIT, 3), f"{tag}: the drawer is on top of the More page", js("const b=document.querySelector('.hx-side-top [data-act=home]'); const r=b.getBoundingClientRect(); const e=document.elementFromPoint(r.left+30,r.top+r.height/2); return [r.left,r.top,e&&e.outerHTML.slice(0,120)]"))
    pshot(f"pd-{tag}-3-drawer-over-more")
    js("dismissMobileSidebar(); return 1"); time.sleep(0.6)
    check(js("return document.documentElement.classList.contains('hx-more-open')"), f"{tag}: closing the drawer goes back to More")
    # a tile: Scheduled opens its panel and More closes
    js("[...document.querySelectorAll('#hxMore .hx-more-tile')].find(t=>t.textContent.includes('Scheduled')).click(); return 1")
    check(wait("!document.documentElement.classList.contains('hx-more-open') && typeof _currentPanel!=='undefined' && _currentPanel==='tasks'", 5), f"{tag}: the Scheduled tile opens Scheduled", js("return _currentPanel"))
    js("switchPanel('chat'); return 1"); time.sleep(0.6)
    # Connections tile
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.5)
    js("document.querySelector('.hx-side-top [data-act=more]').click(); return 1"); wait("document.documentElement.classList.contains('hx-more-open')", 4); time.sleep(0.4)
    js("[...document.querySelectorAll('#hxMore .hx-more-tile')].find(t=>t.textContent.includes('Connections')).click(); return 1")
    check(wait("document.documentElement.classList.contains('hx-conn-open') && !document.documentElement.classList.contains('hx-more-open')", 5), f"{tag}: the Connections tile opens Connections")
    js("window.hxConnections && hxConnections.close(); return 1"); time.sleep(0.4)
    # settings gear and search bar
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.5)
    js("document.querySelector('.hx-side-top [data-act=more]').click(); return 1"); wait("document.documentElement.classList.contains('hx-more-open')", 4); time.sleep(0.4)
    js("document.querySelector('#hxMore .hx-more-search').click(); return 1")
    check(wait("document.querySelector('.gx-search')", 4), f"{tag}: the search bar opens chat search over More")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); const c=document.querySelector('.gx-search [data-gx=close], .gx-search .gx-circ'); c&&c.click(); return 1"); time.sleep(0.8)
    js("document.querySelector('#hxMore [data-more=settings]').click(); return 1")
    check(wait("_currentPanel==='settings' && !document.documentElement.classList.contains('hx-more-open')", 5), f"{tag}: the gear opens Settings")
    js("switchPanel('chat'); return 1"); time.sleep(0.5)
    # a chat picked in the drawer closes More
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.5)
    js("document.querySelector('.hx-side-top [data-act=more]').click(); return 1"); wait("document.documentElement.classList.contains('hx-more-open')", 4); time.sleep(0.3)
    js("document.querySelector('#hxMore [data-more=menu]').click(); return 1"); time.sleep(0.6)
    r = rect("#sessionList .session-item[data-sid=%r]" % sid)
    x, y = r["l"] + 40, r["t"] + r["h"] / 2  # a real (trusted) tap
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1); cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
    check(wait("!document.documentElement.classList.contains('hx-more-open') && S.session && S.session.session_id===%r" % sid, 6), f"{tag}: picking a chat in the drawer leaves More for that chat")
    # reload: drawer still Home / Projects / More
    reload(4); js(UNWRAP); later(); time.sleep(1)
    js("document.querySelector('#btnHamburger').click(); return 1"); wait("document.querySelector('.sidebar.mobile-open')", 4); time.sleep(0.6)
    rows = js("return [...document.querySelectorAll('.hx-side-top .hx-side-row')].filter(b=>b.getClientRects().length).map(b=>b.textContent.trim())")
    check(rows == ["Home", "Projects", "More"] and not js("return document.documentElement.classList.contains('hx-more-open')"), f"{tag}: after reload the drawer is the same and More is shut", rows)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

def desktop():
    new_tab("about:blank"); cdp("Page.bringToFront")
    cdp("Emulation.setDeviceMetricsOverride", width=1400, height=900, deviceScaleFactor=1, mobile=False)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('.hx-side-top')", 15); time.sleep(2)
    rows = js("return [...document.querySelectorAll('.hx-side-top .hx-side-row')].filter(b=>b.getClientRects().length).map(b=>b.textContent.trim())")
    check("Home" not in rows and "More" not in rows and "Scheduled" in rows and "Connections" in rows, "desktop: sidebar keeps its full rows", rows)
    check(vis(".sidebar .hx-side-brand"), "desktop: brand row stays on desktop")
    hs = js("return [...document.querySelectorAll('.sidebar .hx-side-h')].filter(e=>e.getClientRects().length).map(e=>e.textContent.trim().slice(0,20))")
    check("Projects" in hs and vis(".sidebar [data-act=newproj]"), "desktop: project list and New project stay on desktop", hs)
    cdp("Page.close")

run("dark"); run("light"); desktop()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-phone-drawer-"))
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
