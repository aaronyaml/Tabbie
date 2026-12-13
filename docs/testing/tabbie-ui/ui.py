"""Acceptance test: Tabbie's new look (tabbie-ui.js/css, sidebar.js, gpt-look.js, model-picker.js, hold-menu.js).

Starts a throwaway WebUI (temp HOME and state, demo chats and two projects, a free 127.0.0.1 port, Tabbie's extensions
from this checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max and on desktop, then stops it.
Phone: the drawer's settings button opens Settings; Settings has the Tools rows and no glass switch; More has no
Kanban or Logs; Scheduled and Memory show their list in the page (Memory: item, then Back to the list); the chat ⋯
menu is New chat, Files, Pin, Rename, Add to project, Duplicate, Archive, Delete; Rename renames; the model picker has
the effort slider and Done; no Agents button; the stop button is a filled square; the mic has no hover label; a chat
menu has no copy link / share / export / regenerate title; nothing is selectable while a chat is held.
Desktop: New chat, Projects (dropdown), More; picking a project ticks it and is gone after a reload; More opens in
the main area and a tile closes it; list pages are list + item side by side; Kanban is gone; a list page still works after a reload.
Run:  docs/testing/headless-chrome && python3 docs/testing/tabbie-ui/ui.py [shots_dir]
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
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)[:500]))
    if not ok: fails.append(what)
def J(expr):
    for _ in range(4):
        try: return js(expr)
        except Exception as e:
            if "Illegal return" in str(e) or "evaluation failed" in str(e): raise
            time.sleep(2)
    return js(expr)
def wait(expr, t=8):
    end = time.time() + t
    while time.time() < end:
        try:
            if J("return !!(" + expr + ")"): return True
        except Exception: pass
        time.sleep(0.2)
    return False
def tap(sel, i=0):
    r = J("const b=[...document.querySelectorAll(%r)].filter(e=>e.getClientRects().length)[%d]; if(!b) return null; const r=b.getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]" % (sel, i))
    if not r: return False
    for t in ("mousePressed", "mouseReleased"):
        for k in range(3):
            try: cdp("Input.dispatchMouseEvent", type=t, x=r[0], y=r[1], button="left", clickCount=1); break
            except Exception:
                if k == 2: raise
                time.sleep(2)
    return True
def boot(phone):
    new_tab("about:blank")
    if phone: iphone()
    else: cdp("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    # a background headless tab stalls CSS transitions (the drawer stays off-screen), so act as the focused tab
    cdp("Page.bringToFront"); cdp("Emulation.setFocusEmulationEnabled", enabled=True)
    goto_url(BASE + "/")
    for _ in range(8):
        try: wait_for_load(); break
        except Exception: time.sleep(2)
    wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 30); time.sleep(2.5)
    for k in range(5):
        try: J(UNWRAP); spy(); break
        except Exception:
            if k == 4: raise
            time.sleep(5)
    J("const b=document.querySelector('[data-later]'); b&&b.click(); return 1"); time.sleep(0.4)
NOT_ERR = ("sidecar", ":879", "api/media", "api/kanban", "api/git-info", "HTTP 40", "HTTP 50")
def js_errs(): return [x for x in errs() if not any(n in x for n in NOT_ERR)]

def phone():
    boot(True)
    tag = "iphone"
    for _ in range(3):
        tap("#btnHamburger"); wait("document.querySelector('.sidebar.mobile-open')", 5); time.sleep(0.9)
        tap('.gx-drawer-foot [data-gx="settings"]')
        if wait("_currentPanel==='settings'", 5): break
    time.sleep(0.8)
    g = J("return {panel:_currentPanel, drawer:!!document.querySelector('.sidebar.mobile-open'), sheet:!!document.querySelector('.hx-acct-menu')}")
    check(g["panel"] == "settings" and not g["drawer"] and not g["sheet"], f"{tag}: the drawer's settings button opens Settings (no sheet)", g)
    g = J("return {rows:[...document.querySelectorAll('.gx-set-idx .gx-set-row')].map(r=>r.textContent.trim()), glass:!!document.querySelector('.hx-glass-set:not([hidden])') && getComputedStyle(document.querySelector('.hx-glass-set')).display!=='none', kanban:/kanban/i.test((document.querySelector('.gx-set-idx')||{}).textContent||'')}")
    check(all(x in g["rows"] for x in ["Skills", "Memory", "Spaces", "Agent profiles", "Insights", "Logs"]) and not g["glass"] and not g["kanban"],
          f"{tag}: Settings lists the Tools pages, no glass switch, no Kanban", g)
    pshot("ui-iphone-1-settings")
    J("window.hxMore.open(); return 1"); time.sleep(0.8)
    tiles = J("return [...document.querySelectorAll('.hx-more-tile .hx-more-tl')].map(e=>e.textContent)")
    check("Kanban" not in tiles and "Logs" not in tiles and "Scheduled" in tiles and "Memory" in tiles, f"{tag}: More has no Kanban or Logs", tiles)
    pshot("ui-iphone-2-more")
    tap(".hx-more-tile", tiles.index("Scheduled")); wait("_currentPanel==='tasks'", 5); time.sleep(1)
    g = J("const l=document.querySelector('#panelTasks'); return {inPage:!!l.closest('#mainTasks'), shown:l.getClientRects().length>0, drawer:!!document.querySelector('.sidebar.mobile-open'), empty:getComputedStyle(document.querySelector('#taskDetailEmpty')).display}")
    check(g["inPage"] and g["shown"] and not g["drawer"] and g["empty"] == "none", f"{tag}: Scheduled shows its list in the page, no drawer", g)
    pshot("ui-iphone-3-scheduled")
    J("window.hxMore.open(); return 1"); time.sleep(0.6)
    tap(".hx-more-tile", tiles.index("Memory")); wait("_currentPanel==='memory'", 5); time.sleep(1)
    tap("#memoryPanel .side-menu-item"); time.sleep(1.2)
    g = J("const m=document.querySelector('#mainMemory'); return {detail:m.classList.contains('hx-il-detail'), list:document.querySelector('#memoryPanel').getClientRects().length>0, body:document.querySelector('#memoryDetailBody').getClientRects().length>0}")
    check(g["detail"] and not g["list"] and g["body"], f"{tag}: Memory: picking an item shows it", g)
    pshot("ui-iphone-4-memory-item")
    tap(".hx-panel-back"); time.sleep(0.8)
    g = J("return {panel:_currentPanel, list:document.querySelector('#memoryPanel').getClientRects().length>0, detail:document.querySelector('#mainMemory').classList.contains('hx-il-detail')}")
    check(g["panel"] == "memory" and g["list"] and not g["detail"], f"{tag}: Back on an item returns to the list", g)
    tap(".hx-panel-back"); time.sleep(0.8)
    J("window.hxMore && window.hxMore.close(); switchPanel('chat'); return 1"); time.sleep(0.5)
    sid = IDS["Three.js storm demo"]
    J("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(1.2)
    g = J("const p=document.querySelector('.hx-agents-pill:not(.hx-files-pill)'); return !p || getComputedStyle(p).display==='none'")
    check(g, f"{tag}: no Agents button in the top bar")
    tap("#gxChatMore"); time.sleep(0.6)
    items = J("return [...document.querySelectorAll('.gx-chat-menu .hx-more-item')].map(b=>b.textContent.trim())")
    check(items == ["New chat", "Pin", "Rename", "Add to project", "Duplicate", "Archive", "Delete"] or items == ["New chat", "Files", "Pin", "Rename", "Add to project", "Duplicate", "Archive", "Delete"],
          f"{tag}: the chat menu is short (no Agents, no More)", items)
    pshot("ui-iphone-5-chat-menu")
    tap('.gx-chat-menu [data-gx="Rename"]'); time.sleep(0.8)
    J("const i=document.querySelector('.gx-dialog-input'); i.value='Storm demo renamed'; return 1")
    pshot("ui-iphone-6-rename")
    tap(".gx-dialog .is-primary"); time.sleep(1.5)
    g = J("return S.session.title")
    check(g == "Storm demo renamed", f"{tag}: Rename renames the chat", g)
    J("document.querySelector('#msg').focus(); return 1"); time.sleep(0.5)
    J("window.hxModelPicker.open(); return 1"); time.sleep(1.2)
    g = J("const s=document.querySelector('.hx-mp-slider'); const d=document.querySelector('.hx-mp-done'); return {stops:s?s.querySelectorAll('.hx-mp-sl-stop').length:0, done:!!d && d.getClientRects().length>0, labels:[...document.querySelectorAll('.hx-mp-sl-labels span')].map(e=>e.textContent)}")
    check(g["stops"] == 4 and g["done"] and g["labels"] == ["Auto", "Low", "Medium", "High"], f"{tag}: the model picker has the effort slider and Done", g)
    pshot("ui-iphone-7-picker")
    tap(".hx-mp-done"); time.sleep(0.6)
    check(not J("return document.querySelector('.hx-mp-root').classList.contains('is-open')"), f"{tag}: Done closes the picker")
    J("document.querySelector('#msg').blur(); return 1")
    g = J("const m=document.querySelector('#btnMic'); return {title:m.getAttribute('title'), tip:m.getAttribute('data-tooltip'), has:m.classList.contains('has-tooltip')}")
    check(not g["title"] and not g["tip"] and not g["has"], f"{tag}: the mic has no Dictate hover label", g)
    J("S.busy=true; S.activeStreamId='x'; try{updateSendBtn()}catch(e){}; return 1"); time.sleep(0.6)
    g = J("const b=document.querySelector('#btnSend'); const a=getComputedStyle(b,'::after'); const sv=b.querySelector('svg'); return {stop:b.classList.contains('stop'), w:a.width, h:a.height, radius:a.borderRadius, bg:a.backgroundColor, svg:sv?getComputedStyle(sv).display:'none'}")
    check(g["stop"] and g["w"] == g["h"] == "13px" and g["radius"] not in ("0px", "") and "0, 0, 0, 0" not in g["bg"] and g["svg"] == "none", f"{tag}: while a reply runs, send is a filled rounded square stop", g)
    pshot("ui-iphone-8-stop")
    J("S.busy=false; S.activeStreamId=null; try{updateSendBtn()}catch(e){}; return 1")
    for _ in range(3):
        J("_openSessionActionMenu(S.session, document.querySelector('#gxChatMore')); return 1")
        if wait("document.querySelector('.session-action-menu .ws-opt-name')", 4): break
    time.sleep(0.4)
    g = J("const m=document.querySelector('.session-action-menu'); return m?[...m.querySelectorAll('.ws-opt-name')].map(e=>e.textContent.trim()):null")
    check(g is not None and not any(("link" in x.lower() or "share" in x.lower() or "export" in x.lower() or "title" in x.lower()) for x in g), f"{tag}: chat actions have no copy link, share, export or new title", g)
    J("try{closeSessionActionMenu()}catch(e){}; document.documentElement.classList.add('gx-holding'); return 1")
    g = J("const c=document.createElement('div'); c.className='gx-hold-card'; c.textContent='x'; document.body.append(c); const v=getComputedStyle(c).userSelect||getComputedStyle(c).webkitUserSelect; c.remove(); document.documentElement.classList.remove('gx-holding'); return v")
    check(g == "none", f"{tag}: nothing is selectable while a chat is held", g)
    e = js_errs()
    check(not e, f"{tag}: no JS errors", e)
    cdp("Page.close")

def desktop():
    boot(False)
    tag = "desktop"
    g = J("return {rows:[...document.querySelectorAll('.hx-side-top > .hx-side-row')].filter(e=>e.getClientRects().length).map(e=>e.querySelector('span').textContent), heads:[...document.querySelectorAll('.hx-side .hx-side-h')].map(e=>e.textContent.trim())}")
    check(g["rows"] == ["New chat", "Projects", "More"] and not any(h in ("Projects", "Recents") for h in g["heads"]), f"{tag}: sidebar is New chat, Projects, More (no Projects/Recents headings)", g)
    tap('[data-act="projdrop"]'); time.sleep(0.6)
    g = J("return [...document.querySelectorAll('.hx-proj-dd.is-open .hx-proj-row span')].map(e=>e.textContent)")
    check("Tabbie app" in g and "GaffSwipe" in g, f"{tag}: the Projects dropdown lists the projects", g)
    i = g.index("Tabbie app")
    tap(".hx-proj-dd .hx-proj-row", i); time.sleep(1)
    g = J("return {on:!!document.querySelector('.hx-proj-dd .hx-proj-row.is-on .hx-proj-tick'), cur:(document.querySelector('.hx-proj-cur')||{}).textContent||'', act:typeof _activeProject!=='undefined'?_activeProject:null}")
    check(g["on"] and g["cur"] == "Tabbie app" and g["act"], f"{tag}: picking a project ticks it for the next chat", g)
    shot("ui-desktop-1-projects")
    reload(3); wait("document.querySelector('#msg')", 20); time.sleep(2); J(UNWRAP); spy()
    g = J("return {cur:!!document.querySelector('.hx-proj-cur'), act:typeof _activeProject!=='undefined'?_activeProject:null}")
    check(not g["cur"] and not g["act"], f"{tag}: after a reload no project is picked", g)
    tap('.hx-side-top [data-act="more"]'); time.sleep(0.8)
    g = J("const m=document.querySelector('#hxMore'); return {inMain:!!m.closest('main.main'), open:document.documentElement.classList.contains('hx-more-open'), n:m.querySelectorAll('.hx-more-tile').length}")
    check(g["inMain"] and g["open"] and g["n"] >= 8, f"{tag}: More opens in the main area", g)
    shot("ui-desktop-2-more")
    tiles = J("return [...document.querySelectorAll('.hx-more-tile .hx-more-tl')].map(e=>e.textContent)")
    tap(".hx-more-tile", tiles.index("Skills")); wait("_currentPanel==='skills'", 5); time.sleep(1)
    g = J("const m=document.querySelector('#mainSkills'); return {more:document.documentElement.classList.contains('hx-more-open'), grid:getComputedStyle(m).display, list:!!document.querySelector('#panelSkills').closest('#mainSkills'), chats:document.querySelector('#panelChat').getClientRects().length>0}")
    check(not g["more"] and g["grid"] == "grid" and g["list"] and g["chats"], f"{tag}: a tile opens its page: list and item side by side, chats stay in the sidebar", g)
    shot("ui-desktop-3-skills")
    J("switchPanel('kanban'); return 1"); time.sleep(1)
    g = J("return {panel:_currentPanel, rail:[...document.querySelectorAll('[data-panel=kanban]')].filter(e=>e.getClientRects().length).length}")
    check(g["panel"] != "kanban" and g["rail"] == 0, f"{tag}: Kanban is gone", g)
    # the bare test server has no Caddy page routes (/memory is a 404 there), so reload at / and open the page again
    go(BASE + "/", 3); wait("document.querySelector('#msg') && typeof _currentPanel!=='undefined'", 60); time.sleep(3); J(UNWRAP); spy()
    J("switchPanel('memory'); return 1"); wait("_currentPanel==='memory'", 10); time.sleep(1.2)
    g = J("return {panel:_currentPanel, list:!!document.querySelector('#panelMemory') && !!document.querySelector('#panelMemory').closest('#mainMemory')}")
    check(g["panel"] == "memory" and g["list"], f"{tag}: after a reload a list page still has its list in the page", g)
    e = js_errs()
    check(not e, f"{tag}: no JS errors", e)
    cdp("Page.close")

ONLY = os.environ.get("GX_ONLY", "")
if ONLY in ("", "phone"): phone()
if ONLY in ("", "desktop"): desktop()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-ui-"))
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
        for name, col in (("Tabbie app", "#7B5CFF"), ("GaffSwipe", "#14A89A")):
            urllib.request.urlopen(urllib.request.Request(url + "/api/projects/create", data=json.dumps({"name": name, "color": col}).encode(),
                                                          headers={"Content-Type": "application/json"}), timeout=10).read()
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
