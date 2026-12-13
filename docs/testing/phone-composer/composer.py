"""Acceptance test: the phone composer's focus flow, the ⋯ top bar and one send button, in a throwaway WebUI driven by
the headless test Chrome (nothing touches the live app).
  composer  empty and unfocused it is the slim pill (+ · Ask anything · mic, no send). Focusing it puts the caret at the
            start of "Ask anything" and morphs it (animated) into the card: the text above the +, "Opus Latest" in, a
            wider squircle. Typing brings send in. Leaving it empty goes back to the pill; leaving it with text keeps
            the card, narrower than when focused, with send. A tap on + while focused doesn't move the + away.
  send      no small "Send now" button beside send, even while a reply runs
  top bar   the menu button is two lines; in a chat New chat, Files and Agents fold into one ⋯ whose dropdown has
            New chat, the chat's name, Files, Pin, Archive, More, Delete. Desktop keeps its own layout.
Run:  docs/testing/headless-chrome && python3 docs/testing/phone-composer/composer.py
"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gpt-look"))
import look  # seed(), free_port(), ROOT, PY

ROOT = look.ROOT

DRIVER = r'''
import json, os, time
exec(open(os.environ["GX_HELPERS"]).read())
BASE, IDS = os.environ["GX_URL"], json.loads(os.environ["GX_IDS"])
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
def front():
    cdp("Page.bringToFront"); cdp("Page.setWebLifecycleState", state="active"); cdp("Emulation.setFocusEmulationEnabled", enabled=True)
def boot(path="/"):
    goto_url(BASE + path); wait_for_load()
    wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(2.5)
    spy(); js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1"); time.sleep(0.3)
def rect(sel): return js("const e=document.querySelector(%r); if(!e) return null; const r=e.getBoundingClientRect(); return {t:r.top,b:r.bottom,l:r.left,r:r.right,h:r.height}" % sel)
def has(c): return js("return document.documentElement.classList.contains(%r)" % c)
STATE = """const b=document.querySelector('#composerBox'),r=b.getBoundingClientRect(),m=document.querySelector('#hxModelChip'),
  s=document.querySelector('#btnSend'),t=document.querySelector('#msg'),p=document.querySelector('#btnAttach').getBoundingClientRect(),
  tr=t.getBoundingClientRect(),mic=document.querySelector('#btnMic').getBoundingClientRect();
  return {w:r.width,h:r.height,rad:parseFloat(getComputedStyle(b).borderTopLeftRadius),model:m.getClientRects().length>0&&m.getBoundingClientRect().width>0,
  send:s.getBoundingClientRect().width,align:getComputedStyle(t).textAlign,caret:t.selectionStart,textAbovePlus:tr.bottom<=p.top+2,
  plusTop:p.top,micR:mic.right,boxB:r.bottom}"""
def typed(v): js("const t=document.querySelector('#msg'); t.value=%r; t.dispatchEvent(new Event('input',{bubbles:true})); return 1" % v)

def composer(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); front()
    cdp("Emulation.setDeviceMetricsOverride", width=430, height=932, deviceScaleFactor=3, mobile=True)
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); return 1" % theme)
    boot("/")
    a = js(STATE)
    check(has("gx-pill") and a["h"] < 64 and not a["model"] and a["send"] < 1 and a["align"] == "center",
          f"{tag}: empty and unfocused: the slim pill, Ask anything centred, no model, no send", a)
    js("document.querySelector('#msg').focus(); return 1"); time.sleep(0.05)
    running = js("return document.querySelector('#composerBox').getAnimations().length")
    check(running > 0, f"{tag}: focusing morphs the box (animated, not a jump)", running)
    time.sleep(0.6)
    b = js(STATE)
    check(has("gx-focus") and not has("gx-pill"), f"{tag}: focus turns the pill into the card", b)
    check(b["align"] in ("start", "left") and b["caret"] == 0, f"{tag}: the caret sits at the start of Ask anything", b)
    check(b["textAbovePlus"] and b["model"], f"{tag}: Ask anything moves above the +, Opus Latest comes in", b)
    check(b["w"] > a["w"] + 10 and b["rad"] < a["rad"] + 30 and b["h"] > a["h"] + 25, f"{tag}: the card is wider and taller than the pill", [a, b])
    check(b["send"] < 1, f"{tag}: no send button until there's text", b)
    check(abs(b["boxB"] - a["boxB"]) < 2, f"{tag}: the box grows upward, its bottom stays put", [a["boxB"], b["boxB"]])
    shot(f"composer-{theme}-focus")
    typed("hello there"); wait("document.querySelector('#btnSend').getBoundingClientRect().width>=39", 3); time.sleep(0.2)
    c = js(STATE)
    check(c["send"] > 30 and c["micR"] < b["micR"] - 20, f"{tag}: typing brings send in and nudges the mic left", [b, c])
    shot(f"composer-{theme}-typed")
    # a tap on + while focused: the card holds while the tap lands, the + menu opens
    plus0 = c["plusTop"]
    r = js("const r=document.querySelector('#btnAttach').getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]")
    js("document.querySelector('#msg').value=''; document.querySelector('#msg').dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.4)
    r = js("const r=document.querySelector('#btnAttach').getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2]")
    for t in ("mousePressed", "mouseReleased"):
        cdp("Input.dispatchMouseEvent", type=t, x=r[0], y=r[1], button="left", clickCount=1)
    time.sleep(0.2)
    check(js("return !!document.querySelector('.gx-plus-menu')"), f"{tag}: a tap on + in the focused card opens the + menu", r)
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.8)
    check(has("gx-pill"), f"{tag}: once the tap has landed, the empty composer settles back into the pill")
    # leave with text: the card stays, narrower, with send
    js("document.querySelector('#msg').focus(); return 1"); time.sleep(0.5)
    typed("draft text"); time.sleep(0.3)
    f = js(STATE)
    js("document.querySelector('#msg').blur(); return 1"); time.sleep(0.6)
    d = js(STATE)
    check(not has("gx-pill") and not has("gx-focus") and d["send"] > 30 and d["model"], f"{tag}: leaving it with text keeps the card with send", d)
    check(f["w"] - 24 <= d["w"] < f["w"] - 4, f"{tag}: ...slightly narrower than when focused", [f["w"], d["w"]])
    typed(""); time.sleep(0.6)
    e = js(STATE)
    check(has("gx-pill") and e["send"] < 1 and not e["model"], f"{tag}: emptied and unfocused: back to the pill, no send", e)
    # one send button, even while a reply runs
    js("S.busy=true; S.activeStreamId='x'; window._defaultMessageMode='queue'; document.querySelector('#msg').focus(); return 1")
    typed("follow up"); time.sleep(0.3)
    js("typeof updateSendBtn==='function'&&updateSendBtn(); return 1"); time.sleep(0.3)
    check(not js("return !!document.querySelector('.hxq-composer-now')"), f"{tag}: no Send now button beside send while a reply runs")
    js("S.busy=false; S.activeStreamId=null; return 1"); typed(""); js("document.querySelector('#msg').blur(); return 1")
    # reload: back to the pill
    boot("/")
    check(has("gx-pill"), f"{tag}: after a reload the composer is the pill again")
    # top bar
    hb = js("const b=document.querySelector('#btnHamburger'),c=getComputedStyle(b,'::before'); return {d:c.display,m:c.maskImage.includes('M3.5 8.5h17M3.5 15.5h10'),svg:getComputedStyle(b.querySelector('svg')).opacity}")
    check(hb["d"] == "block" and hb["m"] and hb["svg"] == "0", f"{tag}: the menu button is two lines, the lower one shorter", hb)
    js("loadSession(%r); return 1" % IDS["Roblox research prompt"]); time.sleep(2.5)
    vis = js("""return ['#btnTitlebarNewChat','.hx-files-pill','.hx-agents-pill:not(.hx-files-pill)','#gxChatMore'].map(s=>{const e=document.querySelector(s); return !!(e&&e.getClientRects().length&&e.getBoundingClientRect().width>0)})""")
    check(vis == [False, False, False, True], f"{tag}: in a chat the right side is just ⋯ (no New chat, Files or Agents buttons)", vis)
    js("document.querySelector('#gxChatMore').click(); return 1"); time.sleep(0.5)
    items = js("return [...document.querySelectorAll('.gx-chat-menu > *')].map(e=>e.textContent.trim())")
    check(items[:2] == ["New chat", "Roblox research prompt"] and all(x in items for x in ("Files", "Pin", "Archive", "More", "Delete")),
          f"{tag}: ⋯ opens New chat, the chat's name, Files, Pin, Archive, More, Delete", items)
    m = rect(".gx-chat-menu"); btn = rect("#gxChatMore")
    check(m and not js("return document.querySelector('.gx-chat-menu').classList.contains('is-sheet')") and m["t"] >= btn["b"] and abs(m["r"] - btn["r"]) < 2,
          f"{tag}: the menu drops down from ⋯ (not a bottom sheet)", [m, btn])
    shot(f"composer-{theme}-menu")
    js("document.querySelector('.gx-chat-menu [data-gx=Files]').click(); return 1"); time.sleep(0.8)
    check(js("return !!document.querySelector('.hx-fs.is-open')"),
          f"{tag}: Files in the menu opens the chat's files")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.5)
    js("document.querySelector('#gxChatMore').click(); return 1"); time.sleep(0.4)
    js("document.querySelector('.gx-chat-menu [data-gx=Pin]').click(); return 1"); time.sleep(1)
    check(js("return S.session.pinned===true"), f"{tag}: Pin in the menu pins the chat")
    js("document.querySelector('#gxChatMore').click(); return 1"); time.sleep(0.4)
    check(js("return !!document.querySelector('.gx-chat-menu [data-gx=Unpin]')"), f"{tag}: ...and the menu then offers Unpin")
    js("document.querySelector('.gx-chat-menu [data-gx=Unpin]').click(); return 1"); time.sleep(1)
    js("document.querySelector('#gxChatMore').click(); return 1"); time.sleep(0.4)
    js("document.querySelector('.gx-chat-menu [data-gx=\"New chat\"]').click(); return 1"); time.sleep(1.5)
    check(js("return !document.querySelector('.gx-chat-menu') && (!S.session || S.session.session_id!==%r)" % IDS["Roblox research prompt"]),
          f"{tag}: New chat in the menu starts a new chat")
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")

def desktop():
    tag = "desktop"
    new_tab("about:blank"); front()
    cdp("Emulation.setDeviceMetricsOverride", width=1280, height=820, deviceScaleFactor=1, mobile=False)
    boot("/")
    check(not has("gx-pill"), f"{tag}: the composer stays a card")
    check(not js("const e=document.querySelector('#gxChatMore'); return !!(e&&e.getClientRects().length)"), f"{tag}: no ⋯ button")
    check(not js("return !!document.querySelector('.hxq-composer-now')"), f"{tag}: no Send now button")
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")

composer("dark"); composer("light"); desktop()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-phone-composer-"))
    (tmp / "home").mkdir()
    ids = look.seed(tmp / "state")
    port = look.free_port()
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    log = open(tmp / "server.log", "w")
    srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(look.PY), "--with-requirements", "requirements.txt", "python", "server.py"],
                           cwd=ROOT / "hermes-webui", env=env, stdout=log, stderr=subprocess.STDOUT)
    ok = False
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
                    GX_URL=url, GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"), TABBIE_UI=url)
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
