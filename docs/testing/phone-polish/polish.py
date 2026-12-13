"""Acceptance test: four iPhone fixes, in a throwaway WebUI driven by the headless test Chrome (nothing touches the live app).
  settings  opening Settings on a phone lands on the index: the Appearance section never paints first, not even for a frame
  sheets    the + menu, model picker and workspace sheets are solid: the dimming sits behind them, not through them
  layout    in the installed app the floating buttons sit 12px lower (clear of iOS's status bar blur); no dead band between
            the last reply and the composer; when iOS leaves the page one status-bar height short of the screen, the app,
            its sheets and the dimming stretch over that band (emulated: 872px page on a 932px screen)
  mascot    the Safari/iOS idle clips (.mov) carry premultiplied colour, so Apple's decoder draws no white rim
Run:  docs/testing/headless-chrome && python3 docs/testing/phone-polish/polish.py [shots_dir]
"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gpt-look"))
import look  # seed(), free_port(), ROOT, PY

ROOT = look.ROOT
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")


def mascot_checks():
    """Every .mov frame: colour <= alpha (premultiplied). Straight colour is what drew the white rim."""
    import numpy as np
    out = []
    for d in ("brand/avatar/idle/web", "brand/avatar/motion/web"):
        for mov in sorted((ROOT / d).glob("*.mov")):
            raw = subprocess.run(["ffmpeg", "-v", "error", "-c:v", "hevc", "-i", str(mov), "-vf", "select=not(mod(n\\,20))", "-fps_mode", "passthrough",
                                  "-pix_fmt", "rgba", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
            px = np.frombuffer(raw, np.uint8).reshape(-1, 4).astype(int)
            edge = (px[:, 3] > 10) & (px[:, 3] < 200)
            # premultiplied: on the soft edge the brightest channel averages below alpha (straight colour: ~1.8x alpha)
            ratio = px[edge, :3].max(1).mean() / max(px[edge, 3].mean(), 1) if edge.any() else 0
            out.append((f"{d}/{mov.name}", ratio < 1.15, round(float(ratio), 2)))
    return out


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
def front():  # a hidden headless tab runs no animation frames: no sheet slides in, no dimming fades in
    cdp("Page.bringToFront"); cdp("Page.setWebLifecycleState", state="active"); cdp("Emulation.setFocusEmulationEnabled", enabled=True)
def later(): js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")
def rect(sel): return js("const e=document.querySelector(%r); if(!e) return null; const r=e.getBoundingClientRect(); return {t:r.top,b:r.bottom,l:r.left,r:r.right,h:r.height}" % sel)
def boot(path="/", standalone=False):
    goto_url(BASE + path); wait_for_load()
    wait("document.querySelector('#msg') && document.documentElement.classList.contains('hx-gpt')", 15); time.sleep(2.5)
    spy(); later(); time.sleep(0.3)
    if standalone: js("document.documentElement.classList.add('pwa-standalone'); return 1"); time.sleep(0.3)
def solid(sel):
    return js("""const e=document.querySelector(%r); if(!e) return null; const c=getComputedStyle(e);
      const m=c.backgroundColor.match(/\\/\\s*([\\d.]+)\\s*\\)$/)||c.backgroundColor.match(/rgba\\([^)]*,\\s*([\\d.]+)\\)$/);
      return {bg:c.backgroundColor, alpha: m?Number(m[1]):1, bf:c.backdropFilter||c.webkitBackdropFilter||'none'}""" % sel)
def opened_sheet(tag, sel, name):
    s = solid(sel)
    check(s and s["alpha"] == 1 and s["bf"] in ("none", ""), f"{tag}: the {name} sheet is solid, no dimming shows through", s)
    on_top = js("""const e=document.querySelector(%r); const r=e.getBoundingClientRect(); const t=document.elementFromPoint(r.left+r.width/2, r.top+Math.min(40,r.height/2));
      return !!t && e.contains(t)""" % sel)
    check(on_top, f"{tag}: the {name} sheet sits above the dimming")

def phone(theme):
    tag = f"iphone-{theme}"
    new_tab("about:blank"); front(); iphone()
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('hermes-theme',%r); localStorage.removeItem('gx-vgap-test'); return 1" % theme)
    boot("/")
    check(not js("return document.documentElement.classList.contains('gx-vgap')"), f"{tag}: a normal phone browser gets no stretch")
    # ── settings never flashes Appearance ──
    for attempt in range(3):
        js("""window.__flash=[]; const ms=document.querySelector('#mainSettings');
          const f=()=>{ const sm=ms&&ms.querySelector('.settings-main'); const main=document.querySelector('main.main');
            if(main&&main.classList.contains('showing-settings')){ const ap=document.querySelector('#settingsPaneAppearance');
              const vis=!!sm && sm.getClientRects().length>0 && !!ap && ap.getClientRects().length>0;
              window.__flash.push(vis && !document.documentElement.classList.contains('gx-set-pane')); }
            if(window.__flash.length<90) requestAnimationFrame(f); };
          requestAnimationFrame(f); switchPanel('settings'); return 1""")
        time.sleep(1.8)
        fl = js("return window.__flash")
        check(fl and not any(fl) and js("return document.documentElement.classList.contains('gx-set-index')"),
              f"{tag}: Settings opens straight on the index, Appearance never painted (try {attempt+1}, {len(fl or [])} frames)", fl[:12] if fl else fl)
        js("switchPanel('chat'); return 1"); time.sleep(0.6)
    # the drawer's settings button too
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.9)
    js("""window.__flash=[]; const f=()=>{ const main=document.querySelector('main.main');
        if(main&&main.classList.contains('showing-settings')){ const ap=document.querySelector('#settingsPaneAppearance');
          window.__flash.push(!!ap && ap.getClientRects().length>0 && !document.documentElement.classList.contains('gx-set-pane')); }
        if(window.__flash.length<60 && performance.now()<window.__t0+4000) requestAnimationFrame(f); }; window.__t0=performance.now(); requestAnimationFrame(f);
      document.querySelector('.gx-drawer-foot [data-gx=settings]').click(); return 1""")
    time.sleep(0.8)
    item = js("""const it=[...document.querySelectorAll('[role=menuitem], .hx-more-item, button, a')].find(b=>b.getClientRects().length && /^\\s*Settings\\s*$/.test(b.textContent));
      if(it){it.click(); return true} return false""")
    if item:
        time.sleep(1.5)
        fl = js("return window.__flash")
        check(fl and not any(fl) and js("return document.documentElement.classList.contains('gx-set-index')"), f"{tag}: from the drawer, Settings opens on the index with no Appearance flash", fl[:12] if fl else fl)
    else:
        check(False, f"{tag}: drawer settings menu has a Settings item")
    js("document.querySelector('.gx-set-row[data-sec=appearance]').click(); return 1"); time.sleep(0.6)
    check(js("return document.documentElement.classList.contains('gx-set-pane')") and js("return document.querySelector('#settingsPaneAppearance').getClientRects().length>0"),
          f"{tag}: picking Appearance still opens it")
    js("switchPanel('chat'); return 1"); time.sleep(0.6)
    # ── sheets are solid ──
    js("document.querySelector('#btnTitlebarNewChat').click(); return 1"); time.sleep(0.8)
    js("document.querySelector('#btnAttach').click(); return 1"); wait("document.querySelector('.gx-plus-menu.is-sheet')", 3); time.sleep(0.5)
    opened_sheet(tag, ".gx-plus-menu", "+ menu")
    check(js("return !!document.querySelector('.hx-pop-scrim.is-on')"), f"{tag}: the page behind the + menu is dimmed")
    pshot(f"pp-{tag}-plus")
    js("[...document.querySelectorAll('.gx-plus-menu .hx-more-item')].find(b=>b.dataset.gx==='Workspace').click(); return 1")
    if wait("document.querySelector('#composerWsDropdown.open.is-sheet')", 3):
        time.sleep(0.5); opened_sheet(tag, "#composerWsDropdown", "workspace")
    else:
        check(False, f"{tag}: workspace picker opens as a sheet")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.4)
    if js("return !!document.querySelector('#composerWsDropdown.open')"): js("typeof closeWsDropdown==='function'&&closeWsDropdown(); return 1"); time.sleep(0.4)
    js("const e=document.querySelector('#msg'); e.value='hi'; e.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.6)
    js("document.querySelector('#hxModelChip').click(); return 1")
    if wait("document.querySelector('.hx-mp-root.is-sheet.is-open .hx-mp-panel')", 3):
        time.sleep(0.5); opened_sheet(tag, ".hx-mp-root.is-sheet .hx-mp-panel", "model picker")
        pshot(f"pp-{tag}-model")
    else:
        check(False, f"{tag}: model picker opens as a sheet")
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.5)
    js("const e=document.querySelector('#msg'); e.value=''; e.dispatchEvent(new Event('input',{bubbles:true})); return 1"); time.sleep(0.4)
    # ── no dead band above the composer ──
    js("loadSession(%r); return 1" % IDS["Long chat"]); wait("typeof S!=='undefined'&&S.session&&S.session.session_id===%r" % IDS["Long chat"], 8); time.sleep(2)
    js("const m=document.querySelector('#messages'); m.scrollTop=m.scrollHeight; return 1"); time.sleep(0.8)
    g = js("""const rows=[...document.querySelectorAll('#msgInner .msg-row')].filter(e=>e.getClientRects().length); const last=rows.pop();
      const lb=last.getBoundingClientRect().bottom, ct=document.querySelector('#composerBox').getBoundingClientRect().top; return Math.round(ct-lb)""")
    check(g is not None and g <= 36, f"{tag}: the last reply ends just above the composer ({g}px)", g)
    pshot(f"pp-{tag}-chat-end")
    # ── installed app: buttons clear of the status bar blur ──
    pad = lambda: js("return parseFloat(getComputedStyle(document.querySelector('aside.sidebar')).paddingTop)")
    js("document.documentElement.classList.remove('pwa-standalone'); return 1"); time.sleep(0.4)
    t0, s0 = rect("#btnHamburger")["t"], pad()
    js("document.documentElement.classList.add('pwa-standalone'); return 1"); time.sleep(0.4)
    t1, s1 = rect("#btnHamburger")["t"], pad()
    check(abs((t1 - t0) - 12) < 1.5, f"{tag}: in the installed app the floating buttons sit 12px lower", [t0, t1])
    check(abs((s1 - s0) - 12) < 0.5, f"{tag}: the drawer's brand row moves down with them", [s0, s1])
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.9)
    pshot(f"pp-{tag}-drawer")
    js("typeof dismissMobileSidebar==='function'&&dismissMobileSidebar(); return 1"); time.sleep(0.6)
    e = [x for x in errs() if "sidecar" not in x and ":879" not in x and "api/media" not in x and "api/kanban" not in x]
    check(not e, f"{tag}: no errors", e)
    cdp("Page.close")

def short_page():
    """iOS leaving the page 60px short of a 932px screen: everything stretches to the real bottom."""
    tag = "iphone-short-page"
    new_tab("about:blank"); front()
    def emu(h): cdp("Emulation.setDeviceMetricsOverride", width=430, height=h, deviceScaleFactor=3, mobile=True, screenWidth=430, screenHeight=932)
    emu(872)
    goto_url(BASE + "/"); wait_for_load(); time.sleep(1)
    js("localStorage.setItem('gx-vgap-test','1'); localStorage.setItem('hermes-theme','light'); return 1")
    boot("/", standalone=True)
    st = js("return {on:document.documentElement.classList.contains('gx-vgap'), gap:getComputedStyle(document.documentElement).getPropertyValue('--gx-vgap').trim(), body:Math.round(document.body.getBoundingClientRect().height), ih:innerHeight}")
    check(st["on"] and st["gap"] == "60px" and st["body"] == 932, f"{tag}: the app stretches over the 60px band", st)
    wrap = rect(".composer-wrap")
    check(abs(wrap["b"] - 932) < 1.5, f"{tag}: the composer area reaches the bottom of the screen", wrap)
    js("document.querySelector('#btnAttach').click(); return 1"); wait("document.querySelector('.gx-plus-menu.is-sheet')", 3); time.sleep(0.6)
    sh, sc = rect(".gx-plus-menu"), rect(".hx-pop-scrim")
    check(abs(sh["b"] - 932) < 1.5 and sc and abs(sc["b"] - 932) < 1.5, f"{tag}: the + sheet and the dimming reach the bottom", [sh, sc])
    js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return 1"); time.sleep(0.5)
    js("document.querySelector('#btnHamburger').click(); return 1"); time.sleep(0.9)
    sb = rect("aside.sidebar")
    check(sb and abs(sb["b"] - 932) < 1.5, f"{tag}: the drawer reaches the bottom", sb)
    js("typeof dismissMobileSidebar==='function'&&dismissMobileSidebar(); return 1"); time.sleep(0.5)
    # a keyboard-sized difference is not the bug: no stretch
    emu(560); time.sleep(1.2)
    check(not js("return document.documentElement.classList.contains('gx-vgap')"), f"{tag}: a keyboard-sized shortfall leaves the layout alone")
    emu(872); time.sleep(1.2)
    check(js("return document.documentElement.classList.contains('gx-vgap')"), f"{tag}: back to the short page, stretched again")
    js("localStorage.removeItem('gx-vgap-test'); return 1")
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")

def desktop():
    tag = "desktop"
    new_tab("about:blank"); front()
    cdp("Emulation.setDeviceMetricsOverride", width=1280, height=820, deviceScaleFactor=1, mobile=False)
    boot("/")
    check(not js("return document.documentElement.classList.contains('gx-vgap')"), f"{tag}: no stretch on desktop")
    js("switchPanel('settings'); return 1"); time.sleep(0.8)
    check(js("return document.querySelector('#mainSettings .settings-main').getClientRects().length>0"), f"{tag}: desktop Settings still shows its sections")
    js("switchPanel('chat'); return 1"); time.sleep(0.4)
    cdp("Emulation.clearDeviceMetricsOverride")
    cdp("Page.close")

phone("dark"); phone("light"); short_page(); desktop()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, good, frac in mascot_checks():
        print(("PASS " if good else "FAIL ") + f"mascot: {name} is premultiplied (edge colour / alpha {frac})")
        ok &= good
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-phone-polish-"))
    (tmp / "home").mkdir()
    ids = look.seed(tmp / "state")
    now, msgs = time.time(), []
    for i in range(12):
        msgs += [{"role": "user", "content": f"Question {i}: explain the layout once more?", "timestamp": now - 5000 + i * 200},
                 {"role": "assistant", "content": "A long answer paragraph. " * 25 + f"\n\nPoint {i} done.", "timestamp": now - 4900 + i * 200}]
    (tmp / "state/sessions/longchat0001.json").write_text(json.dumps({
        "session_id": "longchat0001", "title": "Long chat", "workspace": str(tmp / "home"), "model": "claude-opus-5-5",
        "created_at": now - 5000, "updated_at": now + 10, "pinned": False, "archived": False, "messages": msgs,
        "tool_calls": [], "message_count": len(msgs), "manual_title": True}))
    ids["Long chat"] = "longchat0001"
    port = look.free_port()
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    log = open(tmp / "server.log", "w")
    srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(look.PY), "--with-requirements", "requirements.txt", "python", "server.py"],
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
                    GX_URL=url, GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"), TABBIE_UI=url)
        out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=henv, capture_output=True, timeout=600)
        print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
        ok &= "RESULT ALL PASSED" in out.stdout
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)
