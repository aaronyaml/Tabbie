"""Acceptance test for the composer model picker's nested flow, in a real (headless) Chrome.

  provider (Anthropic / OpenAI) -> "<family> latest" rows + More -> families -> that family's versions

Serves index.html with today's webui-extension files and a catalog built from today's plugin code
(executor_choice._subscription_models), so it runs before the helper is restarted. Desktop and iPhone width.
Run:  docs/testing/headless-chrome && python3 docs/testing/model-picker/flow.py [shots_dir]
Exits non-zero on the first failed check. Screenshots go to state/uitest/shots/ (or shots_dir).
"""
import functools
import http.server
import importlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")


def catalog() -> dict:
    sys.path.insert(0, str(ROOT / "plugin"))
    ec = importlib.import_module("command-centre.executor_choice")
    provs = {p: {"name": n, "worker": w, "models": ec._subscription_models(p)}
             for p, n, w in (("anthropic", "Anthropic", "Claude Code"), ("openai", "OpenAI", "Codex"))}
    return {"choice": {"provider": "anthropic", "model": "claude-opus-latest", "effort": None, "default_saved": True},
            "catalog": {"providers": provs, "efforts": ["low", "medium", "high"], "agents": ["claude", "codex"]}}


class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = path.split("?")[0]
        if path.startswith("/ext/"):
            return str(ROOT / "webui-extension" / path[5:])
        return str(HERE / (path.lstrip("/") or "index.html"))

    def do_GET(self):
        if self.path.split("?")[0] == "/catalog.json":
            body = json.dumps(CAT).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, *a):
        pass


DRIVER = r'''
import json, os, time
URL, SHOTS = os.environ["MP_URL"], os.environ["MP_SHOTS"]
CAT = json.loads(os.environ["MP_CAT"])["catalog"]["providers"]
fails = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else "  " + json.dumps(state())))
    if not ok: fails.append(what)
def state():
    return js("""(() => { const panes=[...document.querySelectorAll('.hx-mp-pane')];
      const act=panes.findIndex(p=>!p.inert); const p=panes[act];
      const vis=p ? p.getBoundingClientRect() : null; const fe=document.querySelector('.hx-mp-frame'); const fr=fe ? fe.getBoundingClientRect() : {left:-1};
      return {step: act+1, title: (p&&p.querySelector('.hx-mp-title')||{}).textContent||'',
        rows: p ? [...p.querySelectorAll('.hx-mp-row')].map(r=>({name:r.querySelector('.hx-mp-name').textContent, desc:(r.querySelector('.hx-mp-desc')||{}).textContent||'',
          on:r.classList.contains('is-on'), cur:r.classList.contains('is-current')})) : [],
        inView: !!vis && Math.abs(vis.left-fr.left) < 2,
        open: !!document.querySelector('.hx-mp-root.is-open'), mounted: !!document.querySelector('.hx-mp-root.is-mounted'),
        chip: document.querySelector('.hx-mp-chip-label').textContent}; })()""")
def settle():
    # until the slide and fade finish (headless frames can be slow): same state twice, active pane in view
    last = None
    for _ in range(40):
        time.sleep(0.15)
        st = json.dumps(state())
        j = json.loads(st)
        if st == last and j["open"] == j["mounted"] and (not j["open"] or j["inView"]): return
        last = st
def click(sel):
    js("document.querySelector(%s).click()" % json.dumps(sel)); time.sleep(0.4); settle()
def key(k):
    # keys go to the focused row, as when the user presses them (wait for the page to move focus first)
    for _ in range(20):
        if js("!!document.querySelector('.hx-mp-pane:not([inert])').contains(document.activeElement)"): break
        time.sleep(0.1)
    js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:%s,bubbles:true}))" % json.dumps(k)); time.sleep(0.4); settle()
def pane(sel):
    return ".hx-mp-pane:not([inert]) " + sel
def shot(name):
    capture_screenshot(os.path.join(SHOTS, name + ".png"))
def names(st): return [r["name"] for r in st["rows"]]

def flow(tag):
    js("localStorage.clear()")
    cdp("Page.reload"); time.sleep(2.5)
    cdp("Page.bringToFront")  # a background headless tab gets no animation frames (the panel opens on one)
    check(state()["chip"] == "Opus", f"{tag}: chip starts on Opus")
    click("#hxModelChip"); st = state()
    check(st["open"] and st["step"] == 1 and names(st)[:2] == ["Anthropic", "OpenAI"], f"{tag}: chip opens the provider list as before")
    shot(f"mp-{tag}-1-providers")
    click(pane('[data-provider="anthropic"]')); st = state()
    want = [m["name"].removesuffix(" Latest") for m in CAT["anthropic"]["models"] if m.get("latest")] + ["More"]
    check(st["step"] == 2 and st["inView"] and names(st) == want, f"{tag}: Anthropic shows only the latest rows + More: {names(st)}")
    check(not any(r["name"].endswith(("5.5", "5.2", "5.1")) for r in st["rows"]), f"{tag}: no pinned versions on the provider page")
    shot(f"mp-{tag}-2-anthropic")
    click(pane("[data-more]")); st = state()
    check(st["step"] == 5 and st["inView"] and names(st) == ["Opus", "Fable", "Sonnet", "Haiku"], f"{tag}: More lists the families: {names(st)}")
    shot(f"mp-{tag}-3-families")
    click(pane('[data-family="fable"]')); st = state()
    fab = [m["name"] for m in CAT["anthropic"]["models"] if m.get("pinned") and m["family"] == "fable"]
    check(st["step"] == 6 and st["inView"] and st["title"] == "Fable" and names(st) == fab, f"{tag}: Fable lists its versions: {names(st)}")
    shot(f"mp-{tag}-4-fable-versions")
    pick = fab[-1]
    click(pane('[data-model="%s"]' % [m["id"] for m in CAT["anthropic"]["models"] if m["name"] == pick][0])); time.sleep(0.3)
    st = state()
    check(not st["open"] and st["chip"] == pick, f"{tag}: picking {pick} closes and the chip shows it ({st['chip']})")
    posts = js("window.__posts")
    check(not any(p.get("default") for p in posts) and "fable" not in (js("localStorage.getItem('hx-new-chat-model')") or ""),
          f"{tag}: a pick on the new-chat home is for that chat only, not the new-chat default")
    click("#hxModelChip"); click(pane('[data-provider="anthropic"]')); st = state()
    more = [r for r in st["rows"] if r["name"] == "More"][0]
    check(more["cur"] and more["desc"] == "Using " + pick and not any(r["on"] for r in st["rows"]), f"{tag}: More row says Using {pick}")
    shot(f"mp-{tag}-5-more-current")
    click(pane("[data-more]")); st = state()
    check([r for r in st["rows"] if r["name"] == "Fable"][0]["cur"], f"{tag}: Fable family marked as current")
    click(pane('[data-family="fable"]'))
    check([r for r in state()["rows"] if r["name"] == pick][0]["on"], f"{tag}: {pick} ticked in its versions")
    click(pane("[data-back]")); check(state()["step"] == 5, f"{tag}: Back from versions goes to families")
    key("Escape"); check(state()["step"] == 2, f"{tag}: Escape from families goes to the provider page")
    key("ArrowLeft"); check(state()["step"] == 1, f"{tag}: ArrowLeft goes back to providers")
    click(pane('[data-provider="openai"]')); st = state()
    check(all(r["desc"].startswith("Latest · ") and len(r["desc"]) > 12 for r in st["rows"] if r["name"] != "More"), f"{tag}: Latest rows say what each model is good at: {[r['desc'] for r in st['rows']]}")
    want = [m["name"].removesuffix(" Latest") for m in CAT["openai"]["models"] if m.get("latest")] + ["More"]
    check(st["step"] == 2 and names(st) == want, f"{tag}: OpenAI shows the latest rows + More: {names(st)}")
    shot(f"mp-{tag}-6-openai")
    click(pane("[data-more]")); click(pane('[data-family="sol"]')); st = state()
    sol = [m["name"] for m in CAT["openai"]["models"] if m.get("pinned") and m["family"] == "sol"]
    check(st["step"] == 6 and st["inView"] and names(st) == sol, f"{tag}: GPT Sol lists its versions: {names(st)}")
    shot(f"mp-{tag}-7-sol-versions")
    click(pane("[data-back]")); click(pane("[data-back]"))
    click(pane('[data-model="gpt-sol-latest"]')); time.sleep(0.3)
    st = state(); check(not st["open"] and st["chip"] == "GPT Sol", f"{tag}: picking GPT Sol from the provider page still works")
    click("#hxModelChip"); click(pane('[data-provider="openai"]')); st = state()
    check([r for r in st["rows"] if r["name"] == "More"][0]["desc"] == "Pick a specific version", f"{tag}: More row back to neutral with a latest pick")
    key("Escape"); key("Escape"); check(not state()["open"], f"{tag}: Escape twice closes")
    errs = js("window.__jsErrs || []")
    check(not errs, f"{tag}: no JS errors {errs}")

def newchat(tag):
    # a pick inside a chat is saved for that chat only; leaving for a new chat shows the Settings default again
    js("localStorage.clear()")
    cdp("Page.reload"); time.sleep(2.5); cdp("Page.bringToFront")
    js("window.S={session:{session_id:'abcdef123456'}}"); time.sleep(1.5)
    js("window.__posts=[]")
    click("#hxModelChip"); click(pane('[data-provider="openai"]')); click(pane('[data-model="gpt-sol-latest"]')); time.sleep(0.5)
    check(state()["chip"] == "GPT Sol", f"{tag}: picking GPT Sol in a chat shows it")
    posts = js("window.__posts")
    check(any(p.get("id") == "abcdef123456" and p.get("model") == "gpt-sol-latest" for p in posts) and not any(p.get("default") for p in posts),
          f"{tag}: the chat's pick is saved for that chat only {posts}")
    check("sol" not in (js("localStorage.getItem('hx-new-chat-model')") or ""), f"{tag}: the new-chat default is untouched")
    js("window.S.session=null")
    for _ in range(30):
        if state()["chip"] == "Opus": break
        time.sleep(0.2)
    check(state()["chip"] == "Opus", f"{tag}: a new chat starts back on the default model ({state()['chip']})")

def subpages(tag):
    # every sub-page opens at its full height, whichever sub-page was open last (the frame was once
    # measured while the new page was still display:none and collapsed to a sliver)
    js("localStorage.clear()")
    cdp("Page.reload"); time.sleep(2.5); cdp("Page.bringToFront")
    def reopen():
        # close (a tap outside) and open again on step 1, as the user does
        js("document.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}))"); time.sleep(0.5)
        click("#hxModelChip")
    def frame_h(): return js("document.querySelector('.hx-mp-frame').getBoundingClientRect().height")
    click("#hxModelChip"); st = state()
    order = names(st)
    check(order.index("More models") == order.index("Agents & behaviour") + 1, f"{tag}: More models sits under Agents & behaviour: {order}")
    bg = js("getComputedStyle(document.querySelector('.hx-mp-add .hx-mp-tile')).backgroundColor")
    ref = js("getComputedStyle(document.querySelector('.hx-mp-agentsnav .hx-mp-tile')).backgroundColor")
    check(bg == ref and bg not in ("transparent", "rgba(0, 0, 0, 0)"), f"{tag}: the + tile has the same background as the others ({bg} vs {ref})")
    for sel, nxt in (("[data-manage]", '[data-provider="anthropic"]'), ("[data-agentsnav]", "[data-manage]"),
                     ('[data-provider="openai"]', "[data-agentsnav]"), ("[data-manage]", '[data-provider="openai"]')):
        click(pane(sel)); time.sleep(0.4); h = frame_h()
        check(h > 120, f"{tag}: {sel} opens at full height ({h:.0f}px)")
        click(pane("[data-back]"))
        click(pane(nxt)); time.sleep(0.4); h = frame_h()
        check(h > 120, f"{tag}: {nxt} after {sel} opens at full height ({h:.0f}px)")
        reopen()
    shot(f"mp-{tag}-8-subpage-height")
    js("document.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}))"); time.sleep(0.5)

new_tab(URL); wait_for_load(); time.sleep(1)
cdp("Page.addScriptToEvaluateOnNewDocument", source="window.__jsErrs=[];addEventListener('error',e=>__jsErrs.push(String(e.message)))")
cdp("Emulation.setDeviceMetricsOverride", width=1280, height=860, deviceScaleFactor=2, mobile=False)
flow("desktop")
newchat("desktop")
subpages("desktop")
cdp("Emulation.setDeviceMetricsOverride", width=430, height=932, deviceScaleFactor=3, mobile=True)
cdp("Emulation.setSafeAreaInsetsOverride", insets={"top": 59, "bottom": 34, "left": 0, "right": 0})
flow("iphone")
subpages("iphone")
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''


if __name__ == "__main__":
    CAT = catalog()
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, BU_NAME="headless", BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
               MP_URL=f"http://127.0.0.1:{srv.server_address[1]}/", MP_SHOTS=str(SHOTS), MP_CAT=json.dumps(CAT))
    out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=env, capture_output=True, timeout=240)
    srv.shutdown()
    print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
    sys.exit(0 if "RESULT ALL PASSED" in out.stdout else 1)
