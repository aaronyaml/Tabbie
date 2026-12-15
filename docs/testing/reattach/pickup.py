"""Acceptance test: a chat whose turn was lost is hooked back up to its running job (plugin reattach.py).

1. The real WebUI code, in a temp HOME and state: the hidden turn is accepted, the "No response from provider"
   row is reworded in place and saved, and a second start is refused while the turn runs.
2. A throwaway WebUI in headless Chrome (one tab, phone then desktop): no trigger message in the chat, and the
   live run shows once, under the newest reply, both when Tabbie picked it up and when you typed "continue".
Run:  docs/testing/headless-chrome && python3 docs/testing/reattach/pickup.py [shots_dir]     (--backend: part 1 only)
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("sent_notes", ROOT / "docs/testing/sent-notes/notes.py")
ARGS = [a for a in sys.argv[1:] if a != "--backend"]
BACKEND_ONLY = "--backend" in sys.argv
sys.argv = [sys.argv[0], *ARGS]
notes = importlib.util.module_from_spec(spec); spec.loader.exec_module(notes)

ERR = "**No response from provider:** No response from provider."
RID = "20261215-030333-a8eb54"

BACKEND = r'''
import importlib.util, json, sys, threading, time, os
from pathlib import Path
sys.path.insert(0, os.getcwd())
from api import routes, background_process, models, config
spec = importlib.util.spec_from_file_location("reattach", os.environ["RE_PLUGIN"])
re_ = importlib.util.module_from_spec(spec); spec.loader.exec_module(re_)
sid, rid = os.environ["RE_SID"], os.environ["RE_RID"]
go, seen = threading.Event(), {}
def fake(session_id, msg_text, *a, **k):  # stands in for the hub turn (no model call)
    stream = next((x for x in a if isinstance(x, str) and x in config.STREAMS), None)
    config.register_active_run(stream, session_id=session_id); seen.update(msg=msg_text); go.wait(20); config.unregister_active_run(stream)
routes._run_agent_streaming = fake
def check(ok, what, extra=None):
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else f"  {extra}"), flush=True)
    return ok
ui, oks = re_.WebUI, []
oks.append(check(ui.here() and not ui.active(sid), "the lost chat reads as idle"))
res = ui.start(sid, rid)
oks.append(check(res == "started", "Tabbie starts a turn by itself", res))
for _ in range(100):
    if seen: break
    time.sleep(0.05)
oks.append(check(re_.parse(seen.get("msg")) == rid, "the turn asks for the running job", seen))
oks.append(check(ui.active(sid) and ui.start(sid, rid) == "busy", "no second turn while one runs"))
s = json.loads((Path(os.environ["HERMES_WEBUI_STATE_DIR"]) / "sessions" / f"{sid}.json").read_text())
oks.append(check(s["pending_user_source"] == "delegation_wakeup", "its trigger message is a hidden row", s.get("pending_user_source")))
err = [m for m in s["messages"] if m.get("_error")]
oks.append(check(len(err) == 1 and err[0]["content"] == re_.PICKED_UP, "the error says it was picked up, saved", err))
oks.append(check(ui.start("000000000000", rid) == "gone", "a deleted chat is left alone"))
go.set()
print("BACKEND " + ("PASSED" if all(oks) else "FAILED"), flush=True)
os._exit(0)
'''


def rows(now, typed):
    ask = {"role": "user", "content": "Review the email box change", "timestamp": now - 900}
    out = [ask, {"role": "assistant", "content": ERR, "_error": True, "timestamp": now - 300}]
    out.append({"role": "user", "content": "continue", "timestamp": now - 60} if typed else
               {"role": "user", "content": f"[command-centre]-reattach {RID}", "_source": "delegation_wakeup", "timestamp": now - 60})
    return out + [{"role": "assistant", "content": "Route: Claude Opus 5.5\n\n**Done:** the review is finished.", "timestamp": now - 5}]


def seed(state):
    (state / "sessions").mkdir(parents=True)
    (state / "settings.json").write_text(json.dumps({"onboarding_completed": True}))
    now, ids = time.time(), {"auto": "aaaaaaaaaaa1", "typed": "aaaaaaaaaaa2"}
    for kind, sid in ids.items():
        m = rows(now, kind == "typed")
        (state / "sessions" / f"{sid}.json").write_text(json.dumps({
            "session_id": sid, "title": f"Email box {kind}", "workspace": str(state.parent / "home"), "model": "claude-opus-5-5",
            "created_at": now - 900, "updated_at": now, "pinned": False, "archived": False, "messages": m, "tool_calls": [],
            "message_count": len(m), "manual_title": True}))
    return ids


DRIVER = notes.DRIVER.split("STUB = ")[0] + r'''
STUB = """(()=>{const f=window.fetch,now=Date.now()/1000;window.fetch=async function(u,o){const s=String(u&&u.url||u);
 if(s.includes('sidecar/session?')) return new Response(JSON.stringify({session_id:'x',requests:[{id:'RID',status:'executing',route:'claude',attached_at:now-59,prompt:'Review',summary:{},questions:[],
  agents_list:[{id:'main',name:'Claude Code',kind:'main',parent:null,status:'running',started:now-890,step:'Reading the diff',provider:'claude'}]}]}),{headers:{'Content-Type':'application/json'}});
 return f.apply(this,arguments)};})()"""
def later(): js("const b=document.querySelector('[data-later]'); b&&b.click(); return 1")
INFO = """const t=[...document.querySelectorAll('#messages .assistant-turn')];return {cards:document.querySelectorAll('#messages .hx-agents').length,
 last:!!(t.length&&t[t.length-1].querySelector('.hx-agents')),users:document.querySelectorAll('#messages .msg-row[data-role=user]').length,leak:document.getElementById('messages').innerText.includes('-reattach')}"""
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
for tag in ("phone", "desktop"):
    if tag == "phone": iphone()
    else: cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False)
    for kind, sid in IDS.items():
        go(BASE + "/session/" + sid); later()
        wait("document.querySelector('#messages .hx-agents')", 60); time.sleep(1)
        for again in ("", " after a reload"):
            if again: go(BASE + "/session/" + sid); wait("document.querySelector('#messages .hx-agents')", 60); time.sleep(1)
            i = js(INFO)
            check(i["cards"] == 1 and i["last"], f"{tag}, {kind}: the run shows once, under the newest reply{again}", i)
            check(i["users"] == (1 if kind == "auto" else 2) and not i["leak"], f"{tag}, {kind}: no trigger message in the chat{again}", i)
        capture_screenshot(os.path.join(SHOTS, f"reattach-{tag}-{kind}.png"))
e = [x for x in errs() if "JS " in x or "PROMISE" in x]
check(not e, "no page errors", e)
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''.replace("RID", RID)


def backend() -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-reattach-"))
    try:
        (tmp / "home").mkdir()
        ids = seed(tmp / "state")
        f = tmp / "state/sessions" / f"{ids['auto']}.json"
        s = json.loads(f.read_text()); s["messages"] = s["messages"][:2]; s["message_count"] = 2; f.write_text(json.dumps(s))
        env = {"HOME": str(tmp / "home"), "HERMES_HOME": str(tmp / "home/.hermes"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
               "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_STATE_DIR": str(tmp / "state"),
               "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home"), "RE_PLUGIN": str(ROOT / "plugin/command-centre/reattach.py"),
               "RE_SID": ids["auto"], "RE_RID": RID}
        out = subprocess.run(["uv", "run", "-q", "--no-project", "--python", str(notes.PY), "--with-requirements", "requirements.txt", "python", "-c", BACKEND],
                             cwd=ROOT / "hermes-webui", env=env, capture_output=True, text=True, timeout=300)
        print(out.stdout, "" if "BACKEND PASSED" in out.stdout else out.stderr[-4000:], sep="")
        return "BACKEND PASSED" in out.stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if not backend():
        sys.exit(1)
    if not BACKEND_ONLY:
        notes.seed = seed
        notes.main(DRIVER)
