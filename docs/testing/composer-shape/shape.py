"""Acceptance test: the composer's shapes and tint, and the slim "While you were away" strip.

Starts a throwaway WebUI (temp HOME and state, demo chats, a free 127.0.0.1 port, Tabbie's extensions from this
checkout), drives it in the headless test Chrome as an iPhone 15 Pro Max (dark and light) and on desktop, then stops it.
Checks: resting and empty, the composer is a true capsule (its drawn outline's radius is half its height); focused or
holding text it is the continuous-corner squircle (radius concentric with the send button, 23 to 34, 0.6 smoothing,
not a circle arc), with the wing ring
drawn as the band around the same shape; the glass is a see-through tint (alpha .5 to .75) over a blur, not a fill;
the "While you were away" updates (a stubbed replay of 45 steps) show as one small pill above the composer (no status line), open into
a one-line-per-step list on tap and go away with ×; all of it again after a reload.
Run:  docs/testing/headless-chrome && python3 docs/testing/composer-shape/shape.py [shots_dir]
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
def tap(sel):
    r = js("const b=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); if(!b) return null; const r=b.getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]" % sel)
    if not r: return False
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=r[0], y=r[1], button="left", clickCount=1); cdp("Input.dispatchMouseEvent", type="mouseReleased", x=r[0], y=r[1], button="left", clickCount=1)
    return True
SHAPE = ("const b=document.querySelector('#composerBox'); const s=getComputedStyle(b), f=getComputedStyle(b,'::before'), a=getComputedStyle(b,'::after');"
         "const al=(c)=>{const m=(c.match(/rgba?\\(([^)]+)\\)/)||[])[1]; if(!m) return null; const p=m.split(/[ ,\\/]+/).filter(Boolean); return p.length>3?parseFloat(p[3]):1};"
         "return {sq:document.documentElement.classList.contains('gx-sq'), h:b.offsetHeight, w:b.offsetWidth, r:b.style.getPropertyValue('--gx-sq-r'),"
         " clip:f.clipPath, ring:a.clipPath, bf:f.backdropFilter||f.webkitBackdropFilter, alpha:al(f.backgroundColor), boxbg:s.backgroundColor}")
FIT = ("const b=document.querySelector('#composerBox'); const f=getComputedStyle(b,'::before'), a=getComputedStyle(b,'::after');"
       "return {w:b.offsetWidth, h:b.offsetHeight, fw:parseFloat(f.width), fh:parseFloat(f.height), aw:parseFloat(a.width), ah:parseFloat(a.height)}")
def fit_check(tag, what):
    # the clip paths are drawn for the box's outer size: the glass layer must be exactly that size (the ring 1px
    # larger all round), or the shape's right and bottom ends fall outside it and get cut flat
    g = js(FIT)
    check(abs(g["fw"] - g["w"]) < 0.6 and abs(g["fh"] - g["h"]) < 0.6 and abs(g["aw"] - g["w"] - 2) < 0.6 and abs(g["ah"] - g["h"] - 2) < 0.6,
          f"{tag}: {what}, the glass and ring are the drawn shape's size (no ends cut flat)", g)

def settle(t=8):
    # the pill-to-card change animates; on a slow machine 1.2s can still be mid-way, so wait for the
    # card's size and glass to stop changing before measuring
    end, prev = time.time() + t, None
    while time.time() < end:
        cur = js("const b=document.querySelector('#composerBox'); return [b.offsetWidth, b.offsetHeight, getComputedStyle(b,'::before').backgroundColor, b.style.getPropertyValue('--gx-sq-r')]")
        if cur == prev: return
        prev = cur; time.sleep(0.4)

def shape_checks(tag):
    g = js(SHAPE)
    fit_check(tag, "resting")
    check(g["sq"] and g["clip"].startswith("path(") and abs(float(g["r"].rstrip("px")) - g["h"] / 2) < 0.6,
          f"{tag}: resting, the composer is a capsule (radius = half its height)", g)
    check("blur" in (g["bf"] or "") and g["alpha"] is not None and 0.5 <= g["alpha"] <= 0.75, f"{tag}: the glass is a tint over a blur, not a fill", g)
    pshot(f"cs-{tag}-1-pill")
    js("const e=document.querySelector('#msg'); e.focus(); e.value='Make the storm darker'; e.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(1.2)
    settle()
    g = js(SHAPE)
    fit_check(tag, "focused")
    R = float(g["r"].rstrip("px"))
    check(23 <= R <= 34 and g["clip"].startswith("path(") and g["ring"].startswith("path(evenodd"), f"{tag}: focused with text, the card is the squircle (radius 23 to 34, concentric with send) with its ring around the same shape", g)
    # continuous corners: the curve starts ~1.6r from the corner (a plain circle arc would start at r)
    first = g["clip"].split('"')[1].split("c")[0]
    x0 = float(first[1:].split()[0])
    check(abs((g["w"] - x0) - R * 1.6) < 0.6, f"{tag}: the corner eases out over 1.6x the radius (smoothed, not a circle)", [g["w"], first])
    check("blur" in (g["bf"] or "") and g["alpha"] is not None and 0.6 <= g["alpha"] <= 0.8, f"{tag}: focused, the glass firms up a little but stays a tint", g)
    pshot(f"cs-{tag}-2-card")
    js("const e=document.querySelector('#msg'); e.blur(); return 1"); time.sleep(0.8)
    g = js(SHAPE)
    check(g["r"] == "%gpx" % R, f"{tag}: left with text, still the same squircle", g)
    js("const e=document.querySelector('#msg'); e.value=''; e.dispatchEvent(new Event('input',{bubbles:true})); e.blur(); return 1"); time.sleep(0.8)

STUB = ("const now=Date.now()/1000; const evs=Array.from({length:45},(_,i)=>({seq:i+1,kind:i%3?'tool':'started',at:now-900+i*20,"
        "text:i%3?('Bash: cd ~/hermes && python3 - <<EOF p=docs/testing/phone-back/back.py; s=open(p).read() s=s.replace(check(blur in g) step '+i+')'):'Rendering preview frames to check the chart'}));"
        "const d={request_id:'r-test',status:'executing',paused:false,last_seq:45,updated:now,prompt:'completely remove the Tabbie Working, Running a tool, Thinking part from chats, remove outlines from UI, i.e. text boxes, sidebar, settings box',events:evs};"
        "if(!window.__gxF){window.__gxF=window.fetch;} window.fetch=(u,o)=>String(u).includes('run/replay')?Promise.resolve(new Response(JSON.stringify(d),{status:200,headers:{'Content-Type':'application/json'}})):window.__gxF(u,o);"
        "Object.keys(localStorage).filter(k=>k.startsWith('hx-run-cursor:')).forEach(k=>localStorage.removeItem(k)); return 1")
def replay_checks(tag, phone):
    later(); wait("!document.querySelector('#hxHelperConsent')", 3)
    js(STUB); js("window.hxRunReplay.close(false); window.hxRunReplay.check('return'); return 1")
    check(wait("document.querySelector('.hx-replay .hx-replay-inner')", 6), f"{tag}: the missed updates show")
    time.sleep(0.6)
    g = js("const c=document.querySelector('.hx-replay-inner'), b=document.querySelector('#composerBox'); const r=c.getBoundingClientRect(), q=b.getBoundingClientRect(); const s=getComputedStyle(c);"
           "return {h:r.height, bottom:r.bottom, ctop:q.top, w:r.width, cw:q.width, bf:s.backdropFilter||s.webkitBackdropFilter, border:s.borderTopWidth, list:getComputedStyle(document.querySelector('.hx-replay-more')).display,"
           " title:c.querySelector('.hx-replay-txt b').textContent, sub:!!c.querySelector('.hx-replay-sub')}")
    check(g["h"] <= 44 and g["list"] == "none", f"{tag}: collapsed, it is one small pill (at most 44px)", g)
    check(g["bottom"] <= g["ctop"] + 1 and g["w"] < g["cw"] - 40, f"{tag}: it sits right above the composer, narrower than it (no second input box)", g)
    check("blur" in (g["bf"] or "") and g["border"] == "0px", f"{tag}: it is the same frameless glass as the composer", g)
    check(g["title"] == "45 updates while you were away" and not g["sub"], f"{tag}: it says how many updates, with no status line under it", g)
    pshot(f"cs-{tag}-3-away-strip")
    js("window.__gxCard=document.querySelector('.hx-replay'); return 1")
    hit = js("const b=document.querySelector('.hx-replay-head'); const r=b.getBoundingClientRect(); const e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2); return e===b||b.contains(e)?true:(e?e.outerHTML.slice(0,160):'nothing')")
    check(hit is True, f"{tag}: a tap on the strip lands on it", hit)
    tap(".hx-replay-head")
    time.sleep(0.5)
    g = js("const c=document.querySelector('.hx-replay-inner'), l=document.querySelector('.hx-replay-list'); const li=[...l.children];"
           "return {open:document.querySelector('.hx-replay').classList.contains('is-open'), h:c.getBoundingClientRect().height, vh:innerHeight, n:li.length,"
           " same:window.__gxCard===document.querySelector('.hx-replay'), oneLine:li.every(x=>x.getBoundingClientRect().height<30), atEnd:l.scrollTop+l.clientHeight>=l.scrollHeight-2}")
    check(g["open"] and g["n"] == 45 and g["oneLine"] and g["atEnd"], f"{tag}: a tap opens the list, one line per step, scrolled to the newest", g)
    check(g["h"] <= g["vh"] * (0.5 if phone else 0.6), f"{tag}: opened, it still leaves most of the screen to the chat", g)
    pshot(f"cs-{tag}-4-away-open")
    tap(".hx-replay-head"); time.sleep(0.4)
    check(not js("return document.querySelector('.hx-replay').classList.contains('is-open')"), f"{tag}: a second tap folds it back")
    tap(".hx-replay-x"); time.sleep(0.4)
    check(not js("return !!document.querySelector('.hx-replay')") and js("return (JSON.parse(localStorage.getItem('hx-run-cursor:r-test'))||{}).seq") == 45,
          f"{tag}: x dismisses it and marks the updates seen")

def run(theme, phone=True):
    tag = ("iphone-" if phone else "desktop-") + theme
    new_tab("about:blank"); cdp("Page.bringToFront")
    if phone: iphone()
    else: cdp("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=2, mobile=False)
    cdp("Page.setWebLifecycleState", state="active")
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    goto_url(BASE + "/"); wait_for_load(); wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(3)
    js(UNWRAP); spy(); later(); time.sleep(0.4)
    sid = IDS["Three.js storm demo"]
    js("loadSession(%r); return 1" % sid); wait("S.session && S.session.session_id===%r" % sid, 8); time.sleep(1.5)
    if phone: shape_checks(tag)
    else:
        g = js(SHAPE)
        check(g["sq"] and 23 <= float(g["r"].rstrip("px")) <= 34 and g["clip"].startswith("path(") and "blur" in (g["bf"] or "") and 0.5 <= (g["alpha"] or 0) <= 0.75,
              f"{tag}: the desktop card is the squircle, a tint over a blur", g)
        fit_check(tag, "desktop")
        pshot(f"cs-{tag}-1-card")
    replay_checks(tag, phone)
    reload(4); js(UNWRAP); later(); time.sleep(1.5)
    g = js(SHAPE)
    check(g["sq"] and g["clip"].startswith("path("), f"{tag} after reload: the shape is drawn again", g)
    replay_checks(tag + " after reload", phone)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x and "api/git-info" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

run("dark"); run("light"); run("dark", phone=False)
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-composer-shape-"))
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
