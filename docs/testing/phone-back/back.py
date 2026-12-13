"""Acceptance test: Back on a page opened from the phone More page goes back to More, Settings' own Back works,
and the composer is glass.

Starts a throwaway WebUI (temp HOME and state, demo chats, a free 127.0.0.1 port, Tabbie's extensions from this
checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max (dark and light) with real taps, then stops it.
Checks: a page opened from More (Settings gear, Scheduled, another panel tile, Connections) has no drawer left over it;
its Back is what a tap hits and returns to More (not a new chat); Settings: a section's Back returns to the list (the
title bar no longer swallows the tap), then Back returns to More; a page opened another way still goes Back to the
chat; it all still works after a reload; the composer (pill and card) is a see-through tint over a blur.
Run:  docs/testing/headless-chrome && python3 docs/testing/phone-back/back.py [shots_dir]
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
def hits(sel):
    return js("const b=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); if(!b) return 'missing'; const r=b.getBoundingClientRect(); const e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2); return !!e && (e===b || b.contains(e)) ? true : (e ? e.outerHTML.slice(0,140) : 'nothing')" % sel)
def tap(sel):
    r = js("const b=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); if(!b) return null; const r=b.getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]" % sel)
    if not r: return False
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=r[0], y=r[1], button="left", clickCount=1); cdp("Input.dispatchMouseEvent", type="mouseReleased", x=r[0], y=r[1], button="left", clickCount=1)
    return True
MORE = "document.documentElement.classList.contains('hx-more-open')"
DRAWER = "document.querySelector('.sidebar.mobile-open')"
def open_more():
    tap("#btnHamburger"); wait(DRAWER, 4); time.sleep(0.6)
    tap(".hx-side-top [data-act=more]"); wait(MORE, 4); wait("!" + DRAWER, 4); time.sleep(0.6)
def tile(label):
    return js("const t=[...document.querySelectorAll('#hxMore .hx-more-tile')].findIndex(t=>t.textContent.trim()===%r); return t<0?null:t+1" % label)
def back_to_more(tag, name, back_sel, shot=None):
    time.sleep(0.9)
    check(not js("return !!" + DRAWER), f"{tag}: {name} opened from More has no drawer left over it")
    h = hits(back_sel)
    check(h is True, f"{tag}: {name}: a tap on Back lands on Back", h)
    if shot: pshot(shot)
    tap(back_sel)
    check(wait(MORE + " && !" + DRAWER, 5), f"{tag}: {name}: Back returns to More", js("return [document.documentElement.className, typeof _currentPanel!=='undefined'&&_currentPanel]"))
    check(js("return typeof _currentPanel==='undefined' || _currentPanel==='chat'") and not js("return document.documentElement.classList.contains('hx-conn-open')"), f"{tag}: {name}: the page behind More is left")
    time.sleep(0.5)

def run(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); cdp("Page.bringToFront"); iphone()
    cdp("Page.setWebLifecycleState", state="active")
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    js(UNWRAP); spy(); later(); time.sleep(0.4)
    # glass composer, the pill on Home
    g = js("const s=getComputedStyle(document.querySelector('#composerBox'),'::before'); const a=(s.backgroundColor.match(/rgba?\\(([^)]+)\\)/)||[])[1]; const al=a&&a.split(',').length>3?parseFloat(a.split(',')[3]):1; return {bf:s.backdropFilter||s.webkitBackdropFilter, alpha:al}")
    check("blur" in (g["bf"] or "") and 0.5 <= g["alpha"] <= 0.75, f"{tag}: the composer pill is a see-through tint over a blur", g)
    pshot(f"pb-{tag}-1-glass-pill")
    sid = IDS["Three.js storm demo"]
    js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(1.2)
    js("const e=document.querySelector('#msg'); e.focus(); e.value='Make the storm darker'; e.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.8)
    g = js("const b=document.querySelector('#composerBox'); const s=getComputedStyle(b,'::before'); return {bf:s.backdropFilter||s.webkitBackdropFilter, bg:s.backgroundColor, ring:getComputedStyle(b,'::after').backgroundImage}")
    check("blur" in (g["bf"] or "") and "rgba" in g["bg"] and "gradient" in g["ring"], f"{tag}: the focused card is glass too", g)
    pshot(f"pb-{tag}-2-glass-card")
    js("const e=document.querySelector('#msg'); e.value=''; e.dispatchEvent(new Event('input',{bubbles:true})); e.blur(); return 1"); time.sleep(0.6)

    # Settings from More's gear: section Back works, then Back to More
    open_more()
    tap("#hxMore [data-more=settings]")
    check(wait("_currentPanel==='settings' && document.documentElement.classList.contains('gx-set-index')", 5), f"{tag}: the gear opens the Settings list")
    time.sleep(0.9)
    check(not js("return !!" + DRAWER), f"{tag}: no drawer left over Settings", js("return document.querySelector('.sidebar').className"))
    pshot(f"pb-{tag}-3-settings-index")
    tap(".gx-set-row[data-sec=appearance]")
    check(wait("document.documentElement.classList.contains('gx-set-pane')", 4), f"{tag}: a row opens its section")
    time.sleep(0.5)
    h = hits(".gx-set-back")
    check(h is True, f"{tag}: Settings section: a tap on Back lands on Back", h)
    pshot(f"pb-{tag}-4-settings-section")
    tap(".gx-set-back")
    check(wait("document.documentElement.classList.contains('gx-set-index') && _currentPanel==='settings'", 4), f"{tag}: section Back returns to the Settings list", js("return document.documentElement.className"))
    time.sleep(0.4)
    back_to_more(tag, "Settings", ".hx-panel-back")
    pshot(f"pb-{tag}-5-back-on-more")
    # Scheduled tile
    i = tile("Scheduled"); tap(f"#hxMore .hx-more-tile:nth-child({i})")
    check(wait("_currentPanel==='tasks'", 5), f"{tag}: Scheduled opens")
    back_to_more(tag, "Scheduled", ".hx-panel-back", f"pb-{tag}-6-scheduled")
    # another panel tile (the first after Connections)
    names = js("return [...document.querySelectorAll('#hxMore .hx-more-tile .hx-more-tl')].map(t=>t.textContent.trim())")
    other = names[names.index("Connections") + 1]
    tap(f"#hxMore .hx-more-tile:nth-child({tile(other)})")
    check(wait("_currentPanel!=='chat' && !" + MORE, 5), f"{tag}: {other} opens", js("return _currentPanel"))
    back_to_more(tag, other, ".hx-panel-back")
    # Connections
    tap(f"#hxMore .hx-more-tile:nth-child({tile('Connections')})")
    check(wait("document.documentElement.classList.contains('hx-conn-open')", 5), f"{tag}: Connections opens")
    back_to_more(tag, "Connections", "[aria-label='Back to chats']", f"pb-{tag}-7-connections")
    # leaving More by the drawer forgets it: Settings opened another way goes Back to the chat
    tap("#hxMore [data-more=menu]"); wait(DRAWER, 4); time.sleep(0.6)
    tap("#sessionList .session-item[data-sid=%r]" % sid)
    check(wait("!" + MORE + " && S.session && S.session.session_id===%r" % sid, 6), f"{tag}: a chat picked in the drawer leaves More")
    js("switchPanel('settings'); return 1"); wait("_currentPanel==='settings'", 4); time.sleep(0.6)
    tap(".hx-panel-back")
    check(wait("_currentPanel==='chat'", 5) and not js("return " + MORE), f"{tag}: Settings not opened from More: Back goes to the chat", js("return [_currentPanel, document.documentElement.className]"))
    # reload, then once more from More
    reload(4); js(UNWRAP); later(); time.sleep(1)
    open_more()
    tap(f"#hxMore .hx-more-tile:nth-child({tile('Scheduled')})"); wait("_currentPanel==='tasks'", 5)
    back_to_more(tag + " after reload", "Scheduled", ".hx-panel-back")
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x and "api/git-info" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

run("dark"); run("light")
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-phone-back-"))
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
