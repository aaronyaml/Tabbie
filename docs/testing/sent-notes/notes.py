"""Acceptance test: messages sent while a reply runs.

Same throwaway WebUI as chat-clean (temp HOME and state, headless Chrome). The helper's worker endpoints are stubbed in the
page (their record is kept in sessionStorage, as the real one is on disk); messages go through the real composer, queue,
forwarder and upload. As an iPhone 15 Pro Max and on desktop: a small "Sending to Tabbie" chip at the end of the reply; once
read, the reply so far folds to a summary, the message follows as a normal bubble with its picture, and the reply carries
on under it; all of it survives a rebuild of the reply and reloads (before and after it is read); one the run never read
comes back in the queue. Then the drawer: no highlight on the open chat, the dot next to its title, the keyboard drops.
Run:  docs/testing/headless-chrome && python3 docs/testing/sent-notes/notes.py [shots_dir]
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

REPLY = "\n\n".join(f"Step {n}: checked part {n} of the change and it holds up, moving on to the next one." for n in range(1, 31))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def seed(state):
    (state / "sessions").mkdir(parents=True)
    (state / "settings.json").write_text(json.dumps({"onboarding_completed": True}))
    now, ids = time.time(), {}
    for i, t in enumerate(TITLES):
        sid = uuid.uuid4().hex[:12]; ids[t] = sid
        msgs = [{"role": "user", "content": f"Help me with: {t.lower()}", "timestamp": now - i * 3600 - 60},
                {"role": "assistant", "content": REPLY, "timestamp": now - i * 3600}]
        (state / "sessions" / f"{sid}.json").write_text(json.dumps({
            "session_id": sid, "title": t, "workspace": str(state.parent / "home"), "model": "claude-opus-5-5",
            "created_at": now - i * 3600 - 60, "updated_at": now - i * 3600, "pinned": False, "archived": False,
            "messages": msgs, "tool_calls": [], "message_count": 2, "manual_title": True}))
    return ids


DRIVER = r'''
import json, os, time
BASE, IDS = os.environ["GX_URL"], json.loads(os.environ["GX_IDS"])
exec(open(os.environ["GX_HELPERS"]).read())
SHOTS = os.environ["GX_SHOTS"]
_js = js
def js(code):  # a busy Mac can miss the harness's 5 s answer time
    for n in range(12):
        try: return _js(code)
        except RuntimeError as e:
            if "timed out" not in str(e) or n == 11: raise
            time.sleep(3)
_wfl = wait_for_load
def wait_for_load(*a, **k):
    for n in range(12):
        try: return _wfl(*a, **k)
        except RuntimeError as e:
            if "timed out" not in str(e) or n == 11: raise
fails = []
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(extra)[:900]), flush=True)
    if not ok: fails.append(what)
    return ok
def wait(cond, secs=40):
    end = time.time() + secs
    while time.time() < end:
        if js("return !!(" + cond + ")"): return True
        time.sleep(0.25)
    return False
def until(f, secs=12):  # frames are slow here (no GPU): wait for the result rather than a fixed time
    end = time.time() + secs
    while time.time() < end and not f(): time.sleep(0.25)
STUB = """(()=>{const f=window.fetch,K='stub-inbox';const get=()=>JSON.parse(sessionStorage.getItem(K)||'[]'),put=v=>sessionStorage.setItem(K,JSON.stringify(v));
 window.__inbox={get,read(){put(get().map(m=>m.state==='waiting'?{...m,state:'delivered',read_at:Date.now()/1000}:m))},miss(){put(get().map(m=>m.state==='waiting'?{...m,state:'missed'}:m))}};
 const J=o=>new Response(JSON.stringify(o),{headers:{'Content-Type':'application/json'}});
 window.fetch=async function(u,o){const s=String(u&&u.url||u);
 if(s.includes('sidecar/worker/messages')) return J({messages:get().filter(m=>s.includes(m.session))});
 if(s.includes('sidecar/worker/requeue')){const b=JSON.parse(o.body),m=get().find(x=>x.id===b.id);put(get().filter(x=>x.id!==b.id));return J({ok:!!m,text:m&&m.text,files:m&&m.files||[]})}
 if(s.includes('sidecar/worker/message')){const b=JSON.parse(o.body),l=get();let m=l.find(x=>x.cid===b.cid);if(!m){m={...b,id:'id'+l.length+Date.now(),request_id:'r1',at:Date.now()/1000,state:'waiting'};put([...l,m])}return J({ok:true,kind:'steer',id:m.id,request_id:'r1'})}
 if(s.includes('sidecar/worker?')) return J({open:true});
 return f.apply(this,arguments)};})()"""
# the settled reply stands in for the running one: cut at step 20, the rest streams in later
LIVE = """const b=[...document.querySelectorAll('.assistant-segment > .msg-body')].pop();window.__b=b;window.__rest=[...b.children].filter(c=>/^Step (2[1-9]|30):/.test(c.textContent));window.__rest.forEach(c=>c.remove());
 S.busy=true;S.activeStreamId='x';const m=document.getElementById('messages');m.scrollTop=m.scrollHeight;return 1"""
INFO = """return [...document.querySelectorAll('#msgInner .hxq-sent')].map(e=>{const r=e.getBoundingClientRect(),q=s=>e.shadowRoot.querySelector('[part='+s+']');
 const m=document.getElementById('messages').getBoundingClientRect(),c=document.getElementById('composerBox').getBoundingClientRect();let p=e.previousElementSibling;
 const i=q('img');return {prev:(p||{textContent:''}).textContent.slice(0,8),label:q('label').textContent,body:q('body').textContent,more:!q('more').hidden,h:Math.round(r.height),
 waiting:e.classList.contains('is-waiting'),img:i?i.naturalWidth:0,seen:r.top>=m.top-1&&r.bottom<=c.top+1,fits:r.right<=innerWidth&&r.left>=0}})"""
SUMS = "return [...document.querySelectorAll('#msgInner .hxq-sum')].map(e=>({text:e.shadowRoot.querySelector('[part=sum-text]').textContent,head:e.shadowRoot.querySelector('[part=sum-head]').textContent}))"
SHOWN = "return [...window.__b.children].filter(c=>/^Step/.test(c.textContent)&&c.getClientRects().length).map(c=>parseInt(c.textContent.slice(5)))"
def send(text, files=False):
    js("window.__send=(async()=>{const m=document.getElementById('msg');m.value=%s;m.dispatchEvent(new Event('input',{bubbles:true}));%s await send()})();return 1" % (json.dumps(text),
       "const c=document.createElement('canvas');c.width=320;c.height=200;const x=c.getContext('2d');x.fillStyle='#7B5CFF';x.fillRect(0,0,320,200);const b=await new Promise(r=>c.toBlob(r));S.pendingFiles=[new File([b],'shot.png',{type:'image/png'})];" if files else ""))
def later(): js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")

def run(tag, sid):
    wait("document.querySelector('.assistant-segment > .msg-body')", 60); time.sleep(1)
    later(); js(LIVE)
    send("btw the student button should be the middle option", files=True)
    check(wait("document.querySelector('.hxq-sent.is-waiting')"), f"{tag}: the message shows straight away as on its way")
    time.sleep(0.5); i = js(INFO)
    check(i and i[0]["label"] == "Sending to Tabbie" and i[0]["h"] <= 34 and i[0]["seen"] and i[0]["fits"], f"{tag}: a small 'Sending to Tabbie' chip, on screen", i)
    pshot(f"sn-{tag}-1-sending")
    js("window.__rest.slice(0,2).forEach(c=>window.__b.appendChild(c));return 1"); until(lambda: js(INFO)[0]["prev"] == "Step 22:")
    check(js(INFO)[0]["prev"] == "Step 22:", f"{tag}: the chip keeps to the end of the reply", js(INFO))
    js("window.__inbox.read();return 1")
    check(wait("document.querySelector('.hxq-sent:not(.is-waiting)')"), f"{tag}: it turns into a message once read")
    time.sleep(1); i = js(INFO); s = js(SUMS)
    check(i[0]["label"].startswith("Sent to Tabbie") and i[0]["prev"] == "Step 22:" and i[0]["h"] > 60, f"{tag}: a normal bubble, at the bottom", i)
    check(i[0]["img"] == 320, f"{tag}: with its picture", i)
    check(len(s) == 1 and js(SHOWN) == [], f"{tag}: the reply so far is folded to a summary", [s, js(SHOWN)])
    js("const p=document.createElement('p');p.textContent='So far: checked 22 parts of the change, all hold up. Next is the student button.';window.__b.appendChild(p);window.__rest.slice(2,6).forEach(c=>window.__b.appendChild(c));return 1")
    until(lambda: js(SUMS) and js(SUMS)[0]["text"].startswith("Checked 22") and js(SHOWN) == [23, 24, 25, 26]); s = js(SUMS)
    check(s and s[0]["text"].startswith("Checked 22 parts") and js(SHOWN) == [23, 24, 25, 26], f"{tag}: the worker's 'So far' line is the summary, the reply carries on under the message", [s, js(SHOWN)])
    js("document.querySelector('.hxq-sum').scrollIntoView({block:'center'});return 1"); time.sleep(0.6)
    pshot(f"sn-{tag}-2-sent")
    js("document.querySelector('.hxq-sum').shadowRoot.querySelector('button').click();return 1"); time.sleep(0.4)
    check(len(js(SHOWN)) == 26, f"{tag}: tapping the summary opens the whole reply", js(SHOWN))
    js("document.querySelector('.hxq-sum').shadowRoot.querySelector('button').click();return 1"); time.sleep(0.4)
    js("const h=[...window.__b.children].filter(c=>!c.matches('.hxq-sent,.hxq-sum')).map(c=>{c=c.cloneNode(true);c.removeAttribute('data-hxq-fold');return c.outerHTML}).join('');window.__b.innerHTML='';window.__b.innerHTML=h;return 1"); until(lambda: js(INFO) and js(INFO)[0]["prev"] == "Step 22:" and js(SHOWN) == [23, 24, 25, 26])
    i = js(INFO)
    check(i[0]["prev"] == "Step 22:" and js(SHOWN) == [23, 24, 25, 26], f"{tag}: the same after the reply is rebuilt", [i, js(SHOWN)])
    check("student button should" not in js("return window.__b.textContent"), f"{tag}: the reply's own text doesn't contain the message")

    # refresh before it is read: still there, still on its way; then read
    send("and make a beta flag"); wait("window.__inbox.get().length===2"); time.sleep(0.5)
    go(BASE + "/session/" + sid); later()
    check(wait("document.querySelectorAll('.hxq-sent').length===2"), f"{tag}: after a refresh both are still shown")
    i = js(INFO)
    check([x["waiting"] for x in i] == [False, True] and js("return getQueuedSessionCount(S.session.session_id)") == 0, f"{tag}: the unread one is still on its way, not queued twice", i)
    js("localStorage.removeItem('hxq-sent-v1');return 1")
    go(BASE + "/session/" + sid); later(); time.sleep(1)
    check(len(js(INFO)) == 2 and js(INFO)[0]["img"] == 320, f"{tag}: shown on a device that never sent them", js(INFO))
    js("window.__inbox.miss();return 1")
    check(wait("getQueuedSessionCount(S.session.session_id)===1 && document.querySelectorAll('.hxq-sent').length===1"), f"{tag}: one the run never read is back in the queue")
    pshot(f"sn-{tag}-3-queue")
    # a queued message with a picture survives a refresh
    js("updateQueueBadge(S.session.session_id);window.__qc=document.getElementById('queueCard').textContent;return 1")
    check("beta flag" in js("return window.__qc"), f"{tag}: and you can see it there")
    go(BASE + "/session/" + sid); later(); time.sleep(1)
    n = js("return {q:getQueuedSessionCount(S.session.session_id),rows:document.querySelectorAll('.msg-row[data-role=user]').length}")
    check(n == {"q": 1, "rows": 1}, f"{tag}: it stays in the queue through a refresh and never sends by itself", n)
    e = [x for x in errs() if "JS " in x or "PROMISE" in x]
    check(not e, f"{tag}: no page errors", e)
    check("Claude" not in js("return document.getElementById('msgInner').innerText"), f"{tag}: nothing says Sent to Claude")

RINGS = """const out=[];document.activeElement&&document.activeElement.blur();
 for(const b of document.querySelectorAll('.sidebar :is(button,a,[role=button],[tabindex="0"]), .gx-drawer-foot button')){ if(!b.getClientRects().length||b.matches('input,textarea')) continue;
 const s=getComputedStyle(b),a=s.boxShadow,bc=s.borderColor; b.style.transition='none'; b.focus({focusVisible:true}); const c=getComputedStyle(b);
 if(document.activeElement===b&&((c.outlineStyle!=='none'&&parseFloat(c.outlineWidth)>0)||c.boxShadow!==a||c.borderColor!==bc)) out.push((b.id||b.className||b.tagName).toString().slice(0,50)+' '+c.outline+' | '+c.boxShadow.slice(0,60)); b.blur(); b.style.transition='';} return out"""
S1, S2 = list(IDS.values())[:2]
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB); iphone(); go(BASE + "/session/" + S1)
run("phone-dark", S1)
# the drawer
js("const m=document.getElementById('msg');m.focus();return 1"); time.sleep(0.4)
check(js("return document.activeElement.id") == "msg", "phone: the message box is focused")
js("toggleMobileSidebar();return 1"); time.sleep(0.8)
check(js("return document.activeElement.id") != "msg", "phone: opening the sidebar lets go of it (keyboard drops)")
js("const r=document.querySelectorAll('#sessionList .session-item:not(.active)')[0];r.classList.add('unread');const d=r.querySelector('.session-attention-indicator');d.className='session-attention-indicator session-state-indicator is-unread';const r2=document.querySelectorAll('#sessionList .session-item:not(.active)')[1];r2.classList.add('streaming');r2.querySelector('.session-attention-indicator').className='session-attention-indicator session-state-indicator is-streaming';return 1"); time.sleep(0.4)
SIDE = "const a=document.querySelector('#sessionList .session-item.active');const r=document.querySelector('#sessionList .session-item.unread');const t=document.createRange();t.selectNodeContents(r.querySelector('.session-title'));const d=r.querySelector('.session-attention-indicator').getBoundingClientRect();return {bg:getComputedStyle(a).backgroundColor,img:getComputedStyle(a).backgroundImage,gap:d.left-t.getBoundingClientRect().right,w:d.width}"
def side(tag):
    v = js(SIDE)
    check(v["bg"] == "rgba(0, 0, 0, 0)" and v["img"] == "none", f"{tag}: no highlight on the open chat", v)
    check(0 <= v["gap"] <= 16 and v["w"] > 0, f"{tag}: the dot sits next to the title", v)
pshot("sn-phone-4-drawer"); side("phone")
check(js(RINGS) == [], "phone: no outline on any sidebar button when it is pressed", js(RINGS))
# a real swipe on the page also drops it
js("closeMobileSidebar();return 1"); time.sleep(0.6); js("document.getElementById('msg').focus();return 1"); time.sleep(0.3)
for kind, x in [("touchStart", 120)] + [("touchMove", x) for x in range(140, 360, 20)]:
    cdp("Input.dispatchTouchEvent", type=kind, touchPoints=[{"x": x, "y": 420}]); time.sleep(0.02)
check(js("return document.activeElement.id") != "msg", "phone: so does swiping it open")
cdp("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
cdp("Page.close")
STANDALONE = False
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False)
go(BASE + "/session/" + S2)
js("document.documentElement.classList.remove('dark');return 1")
run("desktop", S2)
check(js(RINGS) == [], "desktop: no outline on any sidebar button when it is pressed", js(RINGS))
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''

def main(DRIVER):
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-sent-notes-"))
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
        out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=henv, capture_output=True, timeout=900)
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


if __name__ == "__main__":
    main(DRIVER)
