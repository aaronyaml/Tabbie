"""Acceptance test: the ChatGPT-app look (webui-extension/gpt-look.*) in the real WebUI, iPhone and desktop.

Starts a throwaway WebUI (its own temp HOME and state, a few demo chats, a free 127.0.0.1 port, no password,
Tabbie's extensions from this checkout), drives it in the headless test Chrome, then stops it. Nothing touches
the live app, its chats or its settings. The helper (sidecar) isn't reachable there, so its 403s are ignored, and it has no kanban board (the workboard polls it once the page has focus).
Checks, as a user would see them:
  phone   floating round menu / new-chat buttons, no title in a chat; two-line greeting; empty composer is
          one slim pill (+ · "Ask anything" · mic) that grows into the card with text, with the model name
          and a round send in Tabbie's wing gradient; + menu holds Take photo / Choose files / Workspace (opens the picker);
          drawer has big rows and floating New + search / settings; search sheet lists recents, finds by
          title and opens a chat; Settings is an index of grouped rows, a row opens its section, back returns;
          Tabbie's ink in dark mode, white in light; the mascot over the greeting, the name in the gradient,
          the brand glow behind the chat, the wing ring on the focused composer, the drawer's mascot brand row;
          the pill state is right after a reload
  desktop + is a plain plus with a menu (Add files, Workspace), the workspace picker opens beside it, no
          workspace chip in the bar, the composer stays a card
Run:  docs/testing/headless-chrome && python3 docs/testing/gpt-look/look.py [shots_dir]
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

def phone(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); cdp("Page.bringToFront"); iphone()  # front tab: background tabs freeze CSS transitions
    cdp("Page.setWebLifecycleState", state="active")  # and animations: the composer's morph must run to its end
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    js(UNWRAP); spy(); later(); time.sleep(0.4)
    # start from a new chat (the app reopens the last one)
    js("document.querySelector('#btnTitlebarNewChat').click(); return 1"); wait("document.querySelector('#emptyState') && getComputedStyle(document.querySelector('#emptyState')).display!=='none'", 5); time.sleep(0.8)
    want_bg = "rgb(8, 9, 14)" if theme == "dark" else "rgb(255, 255, 255)"
    check(js("return getComputedStyle(document.body).backgroundColor") == want_bg, f"{tag}: page is {want_bg}", js("return getComputedStyle(document.body).backgroundColor"))
    # title bar
    hb, nc = rect("#btnHamburger"), rect("#gxChatMore")
    check(abs(hb["w"] - 48) < 1 and abs(hb["h"] - 48) < 1 and abs(nc["w"] - 48) < 1, f"{tag}: menu and ⋯ are 48px round buttons", [hb, nc])
    check(bg("#btnHamburger") not in CLEAR and js("return getComputedStyle(document.querySelector('#btnHamburger')).borderRadius") == "50%", f"{tag}: round buttons have a fill", bg("#btnHamburger"))
    check(bg(".app-titlebar") in CLEAR and not vis("#appTitlebarTitle"), f"{tag}: no title bar behind them, no title in the chat", bg(".app-titlebar"))
    # greeting
    check(js("return (document.querySelector('#emptyState .gx-sub')||{}).textContent") == "What are you up to?" and vis("#emptyState .gx-sub"), f"{tag}: greeting has its second line")
    lg = rect("#emptyState .empty-logo"); h2 = rect("#emptyState h2")
    check(vis("#emptyState .empty-logo") and lg["w"] >= 70 and lg["b"] <= h2["t"] + 1 and not vis("#hxHome"), f"{tag}: the mascot sits over the greeting (no list)", [lg, h2])
    check("gradient" in img("#emptyState .hx-name") and js("return getComputedStyle(document.querySelector('#emptyState .hx-name')).webkitTextFillColor") in CLEAR,
          f"{tag}: the name is painted in the wing gradient", img("#emptyState .hx-name"))
    glow = js("const s=getComputedStyle(document.querySelector('#mainChat'),'::before'); return {d:s.display, i:s.backgroundImage}")
    check(glow["d"] != "none" and "radial-gradient" in glow["i"] and ("124, 92, 255" in glow["i"] or "48, 84, 253" in glow["i"]), f"{tag}: the brand glow is behind the chat", glow)
    # empty, unfocused composer: one pill
    js("document.activeElement && document.activeElement.blur && document.activeElement.blur(); return 1")
    wait("document.documentElement.classList.contains('gx-pill') && !document.documentElement.classList.contains('gx-morph')", 6); time.sleep(0.3)
    check(js("return document.documentElement.classList.contains('gx-empty')"), f"{tag}: empty draft marks the composer empty")
    box, msg, plus, mic = rect("#composerBox"), rect("#msg"), rect("#btnAttach"), rect("#btnMic")
    row = lambda a: a["t"] + a["h"] / 2
    check(box["h"] <= 60 and abs(row(plus) - row(msg)) < 2 and abs(row(mic) - row(msg)) < 2 and plus["r"] <= msg["l"] + 1 and msg["r"] <= mic["l"] + 1,
          f"{tag}: empty composer is one slim pill: + · text · mic", [box, plus, msg, mic, js("return [document.documentElement.className, document.activeElement && (document.activeElement.id || document.activeElement.className), document.querySelector('#msg').value]")])
    check(js("return document.querySelector('#msg').placeholder") == "Ask anything", f"{tag}: placeholder reads Ask anything")
    check(not vis("#hxModelChip") and not vis("#composerMobileConfigBtn"), f"{tag}: pill shows no model or workspace chip")
    cdp("Emulation.setFocusEmulationEnabled", enabled=True)  # headless: let :focus-within match like a focused window
    js("document.querySelector('#msg').blur(); document.querySelector('#msg').focus(); return 1"); time.sleep(0.9)
    ring = js("const s=getComputedStyle(document.querySelector('#composerBox'),'::after'); return {o:s.opacity, i:s.backgroundImage, f:document.activeElement.id}")
    check(ring["f"] != "msg" or (ring["o"] == "1" and "255, 186, 130" in ring["i"] and "48, 84, 253" in ring["i"]), f"{tag}: focused composer wears the wing ring", ring)
    pshot(f"gx-{tag}-1-empty")
    # with text: the card
    typed("hello there")
    box2 = rect("#composerBox")
    check(not js("return document.documentElement.classList.contains('gx-empty')") and box2["h"] > box["h"] + 20, f"{tag}: text grows the pill into the card", [box["h"], box2["h"]])
    check(vis("#hxModelChip") and js("return document.querySelector('.hx-mp-chip-label').textContent") == "Opus Latest", f"{tag}: card shows the model name")
    check(not vis("#hxModelChip .hx-mp-chip-ic") and not vis("#hxModelChip .hx-mp-chip-chev") and bg("#hxModelChip") in CLEAR, f"{tag}: model is plain text, no icon or chevron")
    wait("document.querySelector('#btnSend').getBoundingClientRect().width>39", 3)
    send = rect("#btnSend")
    check(abs(send["w"] - 40) < 1 and "linear-gradient" in img("#btnSend") and "48, 84, 253" in img("#btnSend") and js("return getComputedStyle(document.querySelector('#btnSend'),'::before').display") == "block",
          f"{tag}: send is a round wing-gradient button with an arrow", [send, img("#btnSend")])
    check(not vis("#composerMobileConfigBtn"), f"{tag}: no workspace chip in the card either")
    pshot(f"gx-{tag}-2-typing")
    # reload keeps the pill state honest (whatever draft comes back)
    reload(4); js(UNWRAP); later(); time.sleep(1)
    st = js("return {empty: document.documentElement.classList.contains('gx-empty'), text: document.querySelector('#msg').value.trim()}")
    check(st["empty"] == (st["text"] == ""), f"{tag}: after reload the composer shape matches the draft", st)
    typed("")
    # + menu
    js("document.querySelector('#btnAttach').click(); return 1"); wait("document.querySelector('.gx-plus-menu')", 3); time.sleep(0.4)
    items = js("return [...document.querySelectorAll('.gx-plus-menu .hx-more-item')].map(b=>b.dataset.gx)")
    check(items[:3] == ["Take photo", "Choose files", "Workspace"], f"{tag}: + menu: Take photo, Choose files, Workspace", items)
    check(not js("const p=document.getElementById('attachChoicePopup'); return !!p && !p.hidden"), f"{tag}: upstream's old attach popup stays shut")
    check(bool(js("return (document.querySelector('.gx-plus-menu .gx-menu-val')||{}).textContent")), f"{tag}: Workspace row names the current workspace")
    pshot(f"gx-{tag}-3-plus")
    js("[...document.querySelectorAll('.gx-plus-menu .hx-more-item')].find(b=>b.dataset.gx==='Workspace').click(); return 1")
    check(wait("document.querySelector('#composerWsDropdown.open')", 3), f"{tag}: Workspace opens the workspace picker")
    check(wait("!document.querySelector('.gx-plus-menu')", 3), f"{tag}: the + menu closes when a row is picked")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.5)
    if js("return !!document.querySelector('#composerWsDropdown.open')"): js("typeof closeWsDropdown==='function'&&closeWsDropdown(); return 1"); time.sleep(0.4)
    # drawer
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(1)
    check(vis(".gx-drawer-foot .gx-new") and vis(".gx-drawer-foot [data-gx=search]") and vis(".gx-drawer-foot [data-gx=settings]"), f"{tag}: drawer has floating New, search and settings")
    check("48, 84, 253" in img(".gx-drawer-foot .gx-new"), f"{tag}: New is the wing-gradient pill", img(".gx-drawer-foot .gx-new"))
    check(vis(".sidebar .hx-side-brand") and "mascot" in img(".sidebar .hx-side-brand", "::before") and not vis(".sidebar .hx-side-brand .hx-side-ic"),
          f"{tag}: drawer opens with the mascot and Tabbie", img(".sidebar .hx-side-brand", "::before"))
    check(js("return getComputedStyle(document.querySelector('.hx-side-top .hx-side-row:not([data-act=new])')).fontSize") == "21px", f"{tag}: drawer rows are big")
    pshot(f"gx-{tag}-4-drawer")
    # search sheet
    js("document.querySelector('.gx-drawer-foot [data-gx=search]').click(); return 1")
    check(wait("document.querySelectorAll('.gx-search .gx-s-row').length>=5", 6), f"{tag}: search opens full screen with recent chats")
    time.sleep(0.5)
    sr = rect(".gx-search")
    check(sr["w"] >= 429 and sr["h"] >= 900 and js("return document.activeElement===document.querySelector('.gx-search input')"), f"{tag}: search covers the screen, field focused", sr)
    js("const i=document.querySelector('.gx-search input'); i.value='storm demo'; i.dispatchEvent(new Event('input',{bubbles:true})); return 1")
    check(wait("[...document.querySelectorAll('.gx-s-row b')].some(b=>b.textContent==='Three.js storm demo')", 6), f"{tag}: typing finds a chat by title")
    pshot(f"gx-{tag}-5-search")
    js("[...document.querySelectorAll('.gx-s-row')].find(r=>r.textContent.includes('Three.js storm demo')).click(); return 1")
    sid = IDS["Three.js storm demo"]
    check(wait("typeof S!=='undefined' && S.session && S.session.session_id===%r && !document.querySelector('.gx-search')" % sid, 8), f"{tag}: picking a result opens that chat")
    time.sleep(1.5)
    check(not vis("#appTitlebarTitle"), f"{tag}: in a chat the title stays hidden")
    pills = js("return [...document.querySelectorAll('.app-titlebar .hx-agents-pill.is-inbar')].filter(b=>b.getClientRects().length).map(b=>Math.round(b.getBoundingClientRect().width))")
    check(all(abs(w - 48) < 1 for w in pills), f"{tag}: Files / Agents in a chat are the same round buttons", pills)
    pshot(f"gx-{tag}-6-chat")
    # settings index
    js("switchPanel('settings'); return 1"); wait("document.documentElement.classList.contains('gx-set-index')", 4); time.sleep(0.6)
    n = js("return document.querySelectorAll('.gx-set-idx .gx-set-row').length")
    check(n >= 6 and not vis("#mainSettings .settings-main") and js("return document.querySelectorAll('.gx-set-group').length") >= 3, f"{tag}: Settings opens on grouped rows ({n})")
    pshot(f"gx-{tag}-7-settings")
    js("document.querySelector('.gx-set-row[data-sec=appearance]').click(); return 1"); time.sleep(0.8)
    b = rect(".gx-set-back")
    check(vis("#settingsPaneAppearance") and not vis(".gx-set-idx") and abs(b["w"] - 48) < 1 and abs(b["h"] - 48) < 1 and abs(b["t"] - hb["t"]) < 2,
          f"{tag}: a row opens its section, with a round back button in the title bar row", b)
    js("document.querySelector('.gx-set-back').click(); return 1"); time.sleep(0.5)
    check(vis(".gx-set-idx") and not vis("#mainSettings .settings-main"), f"{tag}: back returns to the settings index")
    js("switchPanel('chat'); return 1"); time.sleep(0.5)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    js("const b=document.querySelector('.hx-side-top [data-act=new]')||document.querySelector('#btnNewChat'); b&&b.click(); return 1")
    wait("document.querySelector('#emptyState') && getComputedStyle(document.querySelector('#emptyState')).display!=='none'", 5); time.sleep(0.8)
    check(vis("#emptyState .empty-logo") and "gradient" in img("#emptyState .hx-name"), f"{tag}: mascot and gradient name on the new chat screen",
          [vis("#emptyState .empty-logo"), img("#emptyState .hx-name")])
    pshot("gx-desktop-home")
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

def desktop():
    tag = "desktop"
    new_tab("about:blank"); cdp("Page.bringToFront")
    cdp("Emulation.setDeviceMetricsOverride", width=1280, height=820, deviceScaleFactor=1, mobile=False)
    goto_url(BASE + "/session/" + IDS["UK housing briefing"]); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    spy(); later(); time.sleep(0.4)
    check(not js("return [...document.querySelectorAll('#btnAttach svg')].some(s=>s.getClientRects().length)") and js("return getComputedStyle(document.querySelector('#btnAttach'),'::before').display") == "block", f"{tag}: + is a plain plus, not a paperclip")
    check(not vis("#composerWorkspaceGroup") and not vis(".composer-ws-wrap") and vis("#hxModelChip"), f"{tag}: no workspace chip in the bar, model shows")
    check(vis(".composer-footer") and rect("#composerBox")["h"] > 80, f"{tag}: composer stays the card when empty")
    js("document.querySelector('#btnAttach').click(); return 1"); wait("document.querySelector('.gx-plus-menu')", 3); time.sleep(0.3)
    items = js("return [...document.querySelectorAll('.gx-plus-menu .hx-more-item')].map(b=>b.dataset.gx)")
    check(items[:2] == ["Add files", "Workspace"], f"{tag}: + menu: Add files, Workspace", items)
    m, p = rect(".gx-plus-menu"), rect("#btnAttach")
    check(m["b"] <= p["t"] and abs(m["l"] - p["l"]) < 2, f"{tag}: + menu opens just above the +", [m, p])
    shot(f"gx-{tag}-plus")
    js("[...document.querySelectorAll('.gx-plus-menu .hx-more-item')].find(b=>b.dataset.gx==='Workspace').click(); return 1")
    check(wait("document.querySelector('#composerWsDropdown.open')", 3), f"{tag}: Workspace opens the workspace picker")
    time.sleep(0.4)
    d = rect("#composerWsDropdown")
    check(abs(d["l"] - p["l"]) < 80 and d["b"] <= p["t"] + 4, f"{tag}: the picker sits by the +", [d, p])
    shot(f"gx-{tag}-workspace")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.3)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")

try:
    phone("dark"); phone("light"); desktop()
finally:
    pass
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-gpt-look-"))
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
        henv = dict(os.environ, BU_NAME="headless", BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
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
