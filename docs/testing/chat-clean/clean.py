"""Acceptance test: chats without the reply name or live activity rows, no outlines, the composer's new shape,
and new chats that start fresh.

Starts a throwaway WebUI (temp HOME and state, demo chats, a free 127.0.0.1 port, Tabbie's extensions from this
checkout), drives it in the headless test Chrome on desktop (dark and light) and as an iPhone 15 Pro Max, then stops it.
Checks: no "Tabbie" name above replies; a live reply shows only its status line (no "Working" group, no "Running a
tool" / "Thinking" rows); no edge line on the sidebar or its footer, no outlines on the round buttons, settings boxes
and option tiles (the picked one keeps its ring); the composer is a capsule when empty (pill) and the 23px squircle
when focused (card), a see-through tint; a new chat starts in the default workspace with no project, even after a project chat or with a
stale last-workspace default, and goes into a project only when it is picked in the sidebar.
Run:  docs/testing/headless-chrome && python3 docs/testing/chat-clean/clean.py [shots_dir]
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


DRIVER = r"""
import json, os, time
BASE, SHOTS, IDS, HOME = os.environ["GX_URL"], os.environ["GX_SHOTS"], json.loads(os.environ["GX_IDS"]), os.environ["GX_HOME"]
exec(open(os.environ["GX_HELPERS"]).read())
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)[:600]))
    if not ok: fails.append(what)
def later(): js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")
def aj(code):
    js("window.__r=null;(async()=>{try{window.__r=JSON.stringify(await ("+code+"))}catch(e){window.__r=JSON.stringify('ERR '+e.message)}})();return 1")
    for _ in range(60):
        r = js("return window.__r")
        if r: return json.loads(r)
        time.sleep(0.2)
def css(sel, props):
    return js("const e=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); if(!e) return null; const s=getComputedStyle(e); return %s" % (sel, json.dumps(props)) + ".map(p=>s.getPropertyValue(p))")
def clear(c):  # a colour you can't see
    return c is None or c in ("transparent", "rgba(0, 0, 0, 0)") or c.replace(" ", "").endswith(",0)")
def alpha(c):
    m = c.replace(" ", "").split("(")[1].rstrip(")").split(",") if "(" in c else []
    return float(m[3]) if len(m) > 3 else 1.0
SID = list(IDS.values())[0]

def desktop(tag):
    later()
    # replies: no name above them
    check(js("return ![...document.querySelectorAll('#msgInner .msg-role.assistant')].some(e=>e.getClientRects().length)"), f"{tag}: no 'Tabbie' name above replies")
    # outlines
    sb = css("aside.sidebar", ["border-right-width", "border-right-color"])
    check(sb[0] in ("0px",) or clear(sb[1]), f"{tag}: sidebar has no edge line", sb)
    ft = css(".hx-side-foot", ["border-top-width", "border-top-color"])
    check(ft is None or ft[0] == "0px" or clear(ft[1]), f"{tag}: sidebar footer has no line", ft)
    for sel in (".hx-agents-pill", "#hxSidebarToggle"):
        b = css(sel, ["border-top-color"])
        check(b is None or clear(b[0]), f"{tag}: {sel} has no outline", b)
    # composer: the 23px squircle, a see-through tint (on its glass layer), no frame (composer-shape/shape.py covers the shape)
    c = css("#composerBox", ["border-top-left-radius", "border-top-color"])
    g = js("return getComputedStyle(document.querySelector('#composerBox'),'::before').backgroundColor")
    check(c[0] == "23px" and 0.5 <= alpha(g) <= 0.75 and clear(c[1]), f"{tag}: composer is the 23px squircle, a tint, no frame", [c, g])
    pshot(f"cc-{tag}-1-chat")
    # a live reply: only the status line, no 'Working' group or its rows
    js("const t=_createAssistantTurn();t.id='liveAssistantTurn';t.setAttribute('data-live-assistant-turn','1');document.getElementById('msgInner').appendChild(t);"
       "const w=ensureLiveWorklogContainer(_assistantTurnBlocks(t),{});w.querySelector('.tool-worklog-list').innerHTML='<div class=tool-card-row>Running a tool</div><div>Thinking</div>';S.busy=true;return 1")
    time.sleep(2)
    lv = js("const w=document.querySelector('#liveAssistantTurn .live-worklog');const r=w.getBoundingClientRect();const st=document.getElementById('hxLiveStatus');"
            "const role=document.querySelector('#liveAssistantTurn .msg-role');return {h:r.height, op:getComputedStyle(w).opacity, role: role?role.getClientRects().length:0, status: st?st.textContent.trim():''}")
    check(lv["h"] == 0 and lv["op"] == "0" and lv["role"] == 0 and "(" in lv["status"], f"{tag}: a live reply shows only the status line ({lv['status']})", lv)
    pshot(f"cc-{tag}-2-live")
    js("S.busy=false;document.getElementById('liveAssistantTurn').remove();return 1")
    # settings boxes
    js("(document.querySelector('[aria-label=Settings]')||[...document.querySelectorAll('button,a')].find(b=>/Settings/.test(b.textContent))).click();return 1"); time.sleep(2)
    for sel in ("#mainSettings .settings-field", "#mainSettings .theme-pick-btn:not(.active)", "#mainSettings .font-size-pick-btn:not(.active)"):
        b = css(sel, ["border-top-color", "box-shadow"])
        check(b is not None and clear(b[0]) and "0px 0px 0px 1px rgba(255, 255, 255, 0." not in b[1], f"{tag}: {sel} has no outline", b)
    a = css("#mainSettings .theme-pick-btn.active", ["border-top-color"])
    check(a is not None and not clear(a[0]), f"{tag}: the picked theme keeps its ring", a)
    pshot(f"cc-{tag}-3-settings")

new_tab(BASE + "/session/" + SID); time.sleep(4)
cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False)
desktop("desktop-dark")
js("document.documentElement.classList.remove('dark');return 1")
go(BASE + "/session/" + SID); js("document.documentElement.classList.remove('dark');return 1"); time.sleep(1)
desktop("desktop-light")

# new chats: the default workspace and no project, unless a project is picked in the sidebar
WS = HOME + "/projA"
aj("api('/api/workspaces/add',{method:'POST',body:JSON.stringify({path:%r,name:'Proj A'})})" % WS)
pid = aj("api('/api/projects/create',{method:'POST',body:JSON.stringify({name:'Proj A'})})")["project"]["project_id"]
aj("api('/api/projects/bind',{method:'POST',body:JSON.stringify({project_id:%r,workspaces:[%r],default_workspace:%r})})" % (pid, WS, WS))
aj("api('/api/session/update',{method:'POST',body:JSON.stringify({session_id:%r,workspace:%r,model:S.session.model,project_id:%r})})" % (SID, WS, pid))
go(BASE + "/session/" + SID); time.sleep(1)
NEW = "newSession(false).then(()=>({ws:S.session.workspace,proj:S.session.project_id||null}))"
js("window.hxGoHome();return 1"); time.sleep(1.5)
n = aj(NEW)
check(not n["ws"].endswith("/projA") and n["proj"] is None, "a new chat after a project chat starts in the default workspace, no project", n)
go(BASE + "/"); time.sleep(1)
# boot may apply the 'last workspace' (projA) after the sidebar's last paint: the chat made must still be fresh
js("S._profileDefaultWorkspace=%r;return 1" % WS)
n = aj(NEW)
check(not n["ws"].endswith("/projA") and n["proj"] is None, "a new chat ignores a stale last-workspace default", n)
js("window.hxGoHome();return 1"); time.sleep(1.5)
js("_setActiveProjectFilter(%r);return 1" % pid); time.sleep(1.5)
n = aj(NEW)
check(n["ws"].endswith("/projA") and n["proj"] == pid, "with the project picked in the sidebar, a new chat goes into it", n)
js("window.hxGoHome();return 1"); time.sleep(1); js("_setActiveProjectFilter(null);return 1"); time.sleep(1)
cdp("Page.close")

# phone: the same rounded box empty (pill) and focused (card), no outlines on the round buttons
new_tab(BASE + "/session/" + SID); time.sleep(2); iphone(); js("location.reload();return 1"); time.sleep(5); later()
js("const m=document.getElementById('msg');m.value='';m.dispatchEvent(new Event('input',{bubbles:true}));m.blur();return 1"); time.sleep(1)
for theme in ("dark", "light"):
    if theme == "light": js("document.documentElement.classList.remove('dark');return 1"); time.sleep(0.6)
    for _ in range(20):
        if js("return document.documentElement.classList.contains('gx-sq')"): break
        time.sleep(0.2)
    time.sleep(0.5)
    p = css("#composerBox", ["--gx-sq-r", "height"])
    g = js("return getComputedStyle(document.querySelector('#composerBox'),'::before').backgroundColor")
    pill = js("return document.documentElement.classList.contains('gx-pill')")
    check(pill and abs(float(p[0].rstrip("px")) - float(p[1].rstrip("px")) / 2) < 0.6 and 0.5 <= alpha(g) <= 0.75, f"phone-{theme}: the empty pill is a capsule, a tint", [p, g])
    for sel in ("#btnHamburger", "#gxChatMore"):
        b = css(sel, ["border-top-color"])
        check(b is None or clear(b[0]), f"phone-{theme}: {sel} has no outline", b)
    pshot(f"cc-phone-{theme}-1-pill")
    js("const m=document.getElementById('msg');m.focus();m.value='Make the storm darker';m.dispatchEvent(new Event('input',{bubbles:true}));return 1"); time.sleep(1.2)
    for _ in range(20):
        if not js("return document.documentElement.classList.contains('gx-pill')"): break
        time.sleep(0.2)
    c = css("#composerBox", ["--gx-sq-r"])
    check(c[0] == "23px", f"phone-{theme}: the focused card is the 23px squircle", c)
    pshot(f"cc-phone-{theme}-2-card")
    js("const m=document.getElementById('msg');m.value='';m.dispatchEvent(new Event('input',{bubbles:true}));m.blur();return 1"); time.sleep(1)
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
"""

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-chat-clean-"))
    (tmp / "home").mkdir()
    ids = seed(tmp / "state")
    (tmp / "home" / "projA").mkdir()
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
                    GX_URL=url, GX_SHOTS=str(SHOTS), GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"), GX_HOME=str((tmp / "home").resolve()),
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
